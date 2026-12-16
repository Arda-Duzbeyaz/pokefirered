"""Exercise fullscreen controls, multiplayer and save transfers in the Android APK."""

import re
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "netplay"))
from gdb_bridge import WorldConnection

PACKAGE = "org.fireredlink.android.fullscreen"
ACTIVITY = PACKAGE + "/com.swordfish.libretrodroid.SampleActivity"
SAVE_SIZE = 128 * 1024


def adb(*arguments, data=None):
    return subprocess.run(["adb", *arguments], input=data, stdout=subprocess.PIPE,
                          check=True, timeout=30).stdout


def mailbox_rom(read_input=False):
    data = bytearray(0x39D50 - 0x397E8 + 40)
    struct.pack_into("<IHHII8BI", data, 0, 0x4B4E544F, 4, 64, 2, 0, 1, 0, 4, 1, 37, 11, 15, 1, 0)
    struct.pack_into("<IHH", data, 0x40, 0x4B4C4E54, 6, 1320)
    struct.pack_into("<I", data, 0x39D50 - 0x397E8, 0x444C4E54)
    rom = bytearray(0xEC)
    struct.pack_into("<I", rom, 0, 0xEA00002E)  # Branch to the test program after the header.
    rom[0xA0:0xAC] = b"LINK SMOKE  "
    rom[0xB2] = 0x96
    rom[0xBD] = (-sum(rom[0xA0:0xBD]) - 0x19) & 0xFF
    # ARM code copies the fixture to EWRAM and then waits in a loop.
    struct.pack_into("<11I", rom, 0xC0, 0xE59F0018, 0xE28F1020, 0xE59F2018,
                     0xE4913004, 0xE4803004, 0xE2522001, 0x1AFFFFFB, 0xEAFFFFFE,
                     0x020397E8, 0, len(data) // 4)
    payload = rom + data
    if read_input:
        # Read the GBA's active-low KEYINPUT register and publish its direction
        # and A/B bits as the fixture player's X coordinate.
        jump = (len(payload) - 0xE4) // 4
        struct.pack_into("<I", payload, 0xDC, 0xEA000000 | jump)
        payload += struct.pack("<9I", 0xE59F0014, 0xE59F1014, 0xE1D020B0,
                               0xE1E02002, 0xE20220F3, 0xE5C12000, 0xEAFFFFFA,
                               0x04000130, 0x020397FD)
    return bytes(payload).ljust(4096, b"\0")

def cartridge_save(seed):
    save = bytearray(bytes([seed]) * SAVE_SIZE)
    for sector in range(14):
        offset = (14 + sector + 1) * 4096 - 12
        struct.pack_into("<HHII", save, offset, (sector + 9) % 14, 0, 0x08012025, 7)
    return bytes(save)


def wait_for_text(expected, timeout=30):
    deadline = time.monotonic() + timeout
    seen = []
    while time.monotonic() < deadline:
        adb("shell", "uiautomator", "dump", "/sdcard/firered-smoke.xml")
        view = ET.fromstring(adb("exec-out", "cat", "/sdcard/firered-smoke.xml"))
        seen = []
        for node in view.iter("node"):
            for value in (node.get("text", ""), node.get("content-desc", "")):
                if value:
                    seen.append(value)
                    if value.casefold() == expected.casefold():
                        return node
    raise AssertionError(f"{expected!r} missing from Android screen: {seen}")


def bounds(text):
    node = wait_for_text(text)
    return tuple(map(int, re.findall(r"\d+", node.attrib["bounds"])))


def tap(text):
    left, top, right, bottom = bounds(text)
    adb("shell", "input", "tap", str((left + right) // 2), str((top + bottom) // 2))


def menu_item(text):
    tap("Menu")
    tap(text)


class AndroidSmoke(unittest.TestCase):
    def setUp(self):
        adb("shell", "pm", "clear", PACKAGE)
        adb("shell", "run-as", PACKAGE, "mkdir", "-p", "files", "shared_prefs")
        self.write_private("files/test.gba", mailbox_rom())

    def write_private(self, path, data):
        adb("shell", "-T", f"run-as {PACKAGE} tee {path} >/dev/null", data=data)

    def read_private(self, path):
        return adb("exec-out", "run-as", PACKAGE, "cat", path)

    def start_app(self, port=None):
        prefs = ET.Element("map")
        ET.SubElement(prefs, "string", name="rom").text = "test.gba"
        if port is not None:
            ET.SubElement(prefs, "string", name="name").text = "SMOKE"
            ET.SubElement(prefs, "string", name="host").text = "10.0.2.2"
            ET.SubElement(prefs, "int", name="port", value=str(port))
        self.write_private("shared_prefs/firered.xml", ET.tostring(prefs))
        adb("shell", "am", "start", "-W", "-n", ACTIVITY)
        wait_for_text("Offline")

    def test_embedded_core_and_world_connection(self):
        with tempfile.TemporaryDirectory() as tmp:
            world = Path(tmp) / "world.db"
            self.write_private("files/test.gba", mailbox_rom(read_input=True))
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
            server = subprocess.Popen(
                [sys.executable, str(ROOT / "netplay/server.py"), "--port", str(port),
                 "--db", str(world)],
            )
            try:
                self.exercise_app(port, world, Path(tmp) / "observer.json")
            finally:
                server.terminate()
                server.wait(5)

    def exercise_app(self, port, world, observer_identity):
        self.start_app(port)
        menu_item("Multiplayer")
        wait_for_text("10.0.2.2")
        tap("Connect")
        wait_for_text("Connected")
        observer = WorldConnection("127.0.0.1", port, "kanto", "WATCHER", 0, observer_identity)
        observer.connect((1, 0, 4, 1, 37, 30, 15, 1, 0))
        try:
            phone = next(pid for pid, player in observer.players.items() if player["name"] == "SMOKE")
            with sqlite3.connect(world) as database:
                self.check_controls(database, observer)
            self.assertIn(phone, observer.players, "Rotation removed the phone from the world")
        finally:
            observer.close()
        menu_item("Multiplayer")
        tap("Disconnect")
        wait_for_text("Offline")

    def check_controls(self, database, observer):
        def check_world_connection():
            observer.heartbeat_if_due()
            departed = [event for event in observer.poll() if event["type"] == "player_left"]
            self.assertFalse(departed, "The phone disconnected while rotating or using the controls")

        def wait_for_keys(expected):
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                check_world_connection()
                row = database.execute("SELECT x FROM players WHERE trainer_name = 'SMOKE'").fetchone()
                if row == (expected,):
                    return
                time.sleep(.05)
            self.fail(f"GBA input never became {expected:#x}. Last reported input was {row}")

        def hold_button(label, expected):
            left, top, right, bottom = bounds(label)
            x, y = str((left + right) // 2), str((top + bottom) // 2)
            hold = subprocess.Popen(["adb", "shell", "input", "swipe", x, y, x, y, "1400"])
            try:
                wait_for_keys(expected)
            finally:
                hold.wait(timeout=15)
            wait_for_keys(0)

        def check_screen(orientation):
            screen = bounds("Game screen")
            width, height = screen[2] - screen[0], screen[3] - screen[1]
            self.assertAlmostEqual(width / height, 1.5, delta=.02)
            screenshot = adb("exec-out", "screencap", "-p")
            self.assertEqual(screenshot[:8], b"\x89PNG\r\n\x1a\n")
            window_width, window_height = struct.unpack_from(">II", screenshot, 16)
            if orientation == "portrait":
                self.assertGreaterEqual(width, window_width * .98)
                self.assertLess(bounds("Menu")[1], window_height * .035)
                self.assertGreater(bounds("A")[1], screen[3])
            else:
                self.assertGreaterEqual(height, min(window_height, window_width * 2 / 3) * .98)
                self.assertLess(screen[1], window_height * .02)
                self.assertGreater(bounds("A")[0], window_width * .75)
                self.assertLess(bounds("Right")[2], window_width * .25)
            print(f"{orientation}: game {width}x{height} on {window_width}x{window_height}", flush=True)
            folder = Path("android-screenshots")
            folder.mkdir(exist_ok=True)
            (folder / f"{orientation}.png").write_bytes(screenshot)

        wait_for_keys(0)
        check_screen("portrait")
        hold_button("Left", 0x20)
        hold_button("A", 1)
        adb("shell", "settings", "put", "system", "accelerometer_rotation", "0")
        adb("shell", "settings", "put", "system", "user_rotation", "1")
        try:
            time.sleep(2)
            check_screen("landscape")
            hold_button("Up", 0x40)
            hold_button("B", 2)
        finally:
            adb("shell", "settings", "put", "system", "user_rotation", "0")
            time.sleep(2)
        check_screen("portrait")
        hold_button("Right", 0x10)

    def test_import_cartridge_save_and_keep_backup(self):
        old_save = bytes(range(256)) * (SAVE_SIZE // 256)
        self.write_private("files/test.sav", old_save)
        self.start_app()
        imported = cartridge_save(1)
        padded = cartridge_save(2)
        with tempfile.TemporaryDirectory() as tmp:
            for name, data in (
                ("firered-short.sav", b"too short"),
                ("firered-clock.sav", imported + bytes(range(16))),
                ("firered-padded.sav", padded + bytes(SAVE_SIZE)),
                ("firered-unknown.sav", imported + b"unrecognised data after the save"),
            ):
                source = Path(tmp) / name
                source.write_bytes(data)
                adb("push", str(source), f"/sdcard/Download/{name}")

        menu_item("Import Save")
        tap("Show roots")
        tap("Downloads")
        tap("firered-short.sav")
        tap("Import")
        wait_for_text("Could not import save")
        tap("OK")
        self.assertTrue(self.read_private("files/test.sav") == old_save, "Invalid file changed the save")

        menu_item("Import Save")
        tap("firered-clock.sav")
        tap("Import")
        self.wait_for_saved_bytes(imported)
        backups = adb("shell", "run-as", PACKAGE, "ls", "files/save-backups").decode().splitlines()
        self.assertEqual(len(backups), 1)
        self.assertTrue(self.read_private(f"files/save-backups/{backups[0]}") == old_save)

        # Verify that the new core loaded these bytes by forcing another flush.
        self.write_private("files/test.sav", old_save)
        menu_item("Save progress")
        self.wait_for_saved_bytes(imported)

        menu_item("Import Save")
        tap("firered-padded.sav")
        tap("Import")
        self.wait_for_saved_bytes(padded)

        menu_item("Import Save")
        tap("firered-unknown.sav")
        tap("Import")
        wait_for_text("Could not import save")
        tap("OK")
        self.assertTrue(self.read_private("files/test.sav") == padded, "Unknown footer changed the save")

        # Cancel once to exercise cleanup, then export the active cartridge save.
        menu_item("Export Save")
        wait_for_text("FireRed-save.sav")
        adb("shell", "input", "keyevent", "KEYCODE_BACK")
        wait_for_text("Menu")
        self.assertNotIn("pending-save-export",
                         adb("shell", "run-as", PACKAGE, "ls", "files").decode().splitlines())
        self.assertEqual(self.read_private("files/test.sav"), padded)

        menu_item("Export Save")
        wait_for_text("FireRed-save.sav")
        tap("Show roots")
        tap("Downloads")
        tap("Save")
        wait_for_text("Menu")
        exported = adb("exec-out", "cat", "/sdcard/Download/FireRed-save.sav")
        self.assertEqual(exported, padded)
        self.assertEqual(self.read_private("files/test.sav"), padded)

    def wait_for_saved_bytes(self, expected):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.read_private("files/test.sav") == expected:
                return
            time.sleep(0.2)
        self.fail("The running core did not persist the imported save")


if __name__ == "__main__":
    unittest.main(verbosity=2)
