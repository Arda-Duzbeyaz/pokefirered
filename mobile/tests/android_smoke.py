"""Exercise multiplayer and cartridge save import in the Android APK."""

import re
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = "org.fireredlink.android.preview"
ACTIVITY = PACKAGE + "/com.swordfish.libretrodroid.SampleActivity"
SAVE_SIZE = 128 * 1024


def adb(*arguments, data=None):
    return subprocess.run(["adb", *arguments], input=data, stdout=subprocess.PIPE,
                          check=True, timeout=30).stdout


def mailbox_rom():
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
    return bytes(rom + data).ljust(4096, b"\0")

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


def tap(text):
    node = wait_for_text(text)
    left, top, right, bottom = map(int, re.findall(r"\d+", node.attrib["bounds"]))
    adb("shell", "input", "tap", str((left + right) // 2), str((top + bottom) // 2))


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
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
            server = subprocess.Popen(
                [sys.executable, str(ROOT / "netplay/server.py"), "--port", str(port),
                 "--db", str(Path(tmp) / "world.db")],
            )
            try:
                self.exercise_app(port)
            finally:
                server.terminate()
                server.wait(5)

    def exercise_app(self, port):
        self.start_app(port)
        tap("Multiplayer")
        wait_for_text("10.0.2.2")
        tap("Connect")
        wait_for_text("Connected")
        tap("Multiplayer")
        tap("Disconnect")
        wait_for_text("Offline")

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

        tap("Import Save")
        tap("Show roots")
        tap("Downloads")
        tap("firered-short.sav")
        tap("Import")
        wait_for_text("Could not import save")
        tap("OK")
        self.assertTrue(self.read_private("files/test.sav") == old_save, "Invalid file changed the save")

        tap("Import Save")
        tap("firered-clock.sav")
        tap("Import")
        self.wait_for_saved_bytes(imported)
        backups = adb("shell", "run-as", PACKAGE, "ls", "files/save-backups").decode().splitlines()
        self.assertEqual(len(backups), 1)
        self.assertTrue(self.read_private(f"files/save-backups/{backups[0]}") == old_save)

        # Verify that the new core loaded these bytes by forcing another flush.
        self.write_private("files/test.sav", old_save)
        tap("Save")
        self.wait_for_saved_bytes(imported)

        tap("Import Save")
        tap("firered-padded.sav")
        tap("Import")
        self.wait_for_saved_bytes(padded)

        tap("Import Save")
        tap("firered-unknown.sav")
        tap("Import")
        wait_for_text("Could not import save")
        tap("OK")
        self.assertTrue(self.read_private("files/test.sav") == padded, "Unknown footer changed the save")

    def wait_for_saved_bytes(self, expected):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.read_private("files/test.sav") == expected:
                return
            time.sleep(0.2)
        self.fail("The running core did not persist the imported save")


if __name__ == "__main__":
    unittest.main(verbosity=2)
