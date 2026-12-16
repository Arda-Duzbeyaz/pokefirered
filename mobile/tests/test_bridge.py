"""Exercise the compiled portable bridge against the existing Python server."""
import ctypes as c
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = Path(os.environ["FIRERED_BRIDGE_SO"]).resolve()
sys.path.insert(0, str(ROOT / "netplay"))
from gdb_bridge import WorldConnection
PRESENCE, LINK, DIRECT = 0x397E8, 0x39828, 0x39D50


ROSTER = DIRECT + 40


class Core:
    def __init__(self, directory, name, x):
        library = Path(directory) / f"{name}.so"
        shutil.copyfile(BRIDGE, library)
        self.bridge = c.CDLL(str(library))
        self.ram = (c.c_ubyte * 0x40000)()
        self.name = name
        self.identity = Path(directory) / f"{name}.json"
        self.put(PRESENCE, "<IHHII8BI", 0x4B4E544F, 4, 64, 2, 0, 1, 0, 4, 1, 37, x, 15, 1, 0)
        self.put(LINK, "<IHH", 0x4B4C4E54, 6, 1320)
        self.put(DIRECT, "<I", 0x444C4E54)

    def start(self, port):
        assert self.bridge.firered_configure(b"127.0.0.1", port, self.name.encode(), 0, os.fsencode(self.identity))

    def put(self, address, fmt, *values):
        struct.pack_into(fmt, self.ram, address, *values)

    def get(self, address, fmt="<I"):
        return struct.unpack_from(fmt, self.ram, address)[0]

    def frame(self):
        self.bridge.firered_frame(self.ram, len(self.ram))

    def status(self):
        status = c.create_string_buffer(160)
        self.bridge.firered_status(status, len(status))
        return status.value.decode()

    def command(self, action, token):
        self.put(DIRECT + 4, "<III", self.get(DIRECT + 4) + 1, action, token)

    def join(self, generation, activity, token=0):
        self.put(DIRECT + 16, "<I", token)
        self.put(LINK + 8, "<IIHBBIIIII", 1, 0, activity, 255, 0, 0, 0, 0, 0, generation)

    def leave(self):
        self.put(LINK + 8, "<I", 0)


class MobileBridgeTests(unittest.TestCase):
    def make_core(self, name, x):
        return Core(self.temp.name, name, x)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.port = listener.getsockname()[1]
        self.server = subprocess.Popen(
            [sys.executable, str(ROOT / "netplay/server.py"), "--port", str(self.port),
             "--db", str(Path(self.temp.name) / "world.db")],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(self.stopServer)
        self.red = self.make_core("RED", 11)
        self.blue = self.make_core("BLUE", 12)
        for core in (self.red, self.blue):
            core.start(self.port)
            self.addCleanup(core.bridge.firered_disconnect)
        self.until(lambda: all(core.status() == "Connected" for core in (self.red, self.blue)))

    def stopServer(self):
        self.server.terminate()
        self.server.wait(5)

    def until(self, predicate, timeout=6):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for core in (self.red, self.blue):
                core.frame()
            if predicate():
                return
            time.sleep(.009)
        self.fail((self.red.status(), self.blue.status()))

    def test_roster_names_and_live_battle_without_cable(self):
        for core in self.red, self.blue:
            core.put(ROSTER, "<IHH", 0x54534F52, 1, 420)
        self.until(lambda: self.red.get(ROSTER + 8, "<B") == 2)
        self.assertEqual(bytes(self.red.ram[ROSTER + 204:ROSTER + 208]), b"BLUE")
        self.assertNotEqual(self.red.get(ROSTER + 211, "<B"), self.blue.get(ROSTER + 211, "<B"))
        self.blue.put(ROSTER + 392, "<BBHHHBB", 2, 8, 0, 25, 33, 20, 75)
        self.until(lambda: self.red.get(ROSTER + 211, "<B") & 128)
        self.assertEqual(self.red.get(ROSTER + 356), 0)
        target = self.red.get(PRESENCE + 36)
        self.red.put(ROSTER + 388, "<I", target)
        self.until(lambda: self.red.get(ROSTER + 356) == target)
        self.assertEqual(bytes(self.red.ram[ROSTER + 360:ROSTER + 388]),
                         bytes(self.blue.ram[ROSTER + 392:ROSTER + 420]))
        self.assertFalse(self.red.get(LINK + 12) & 4)
        self.blue.put(ROSTER + 392, "<B", 0)
        self.until(lambda: self.red.get(ROSTER + 356) == 0)
        self.assertEqual(self.red.get(ROSTER + 388), target)

    def test_leaving_the_world_clears_counter_labels_and_battle(self):
        self.red.put(ROSTER, "<IHH", 0x54534F52, 1, 420)
        self.blue.put(ROSTER, "<IHH", 0x54534F52, 1, 420)
        self.until(lambda: self.red.get(ROSTER + 8, "<B") == 2)
        self.red.put(ROSTER + 388, "<I", self.red.get(PRESENCE + 36))
        self.blue.put(ROSTER + 392, "<BB", 2, 3)
        self.until(lambda: self.red.get(ROSTER + 360, "<B") == 2)
        self.red.bridge.firered_disconnect()
        self.red.frame()
        self.assertEqual(bytes(self.red.ram[ROSTER + 8:ROSTER + 388]), bytes(380))
        self.assertEqual(bytes(self.red.ram[PRESENCE + 28:PRESENCE + 64]), bytes(36))

    def test_twenty_players_and_legacy_memory_guard(self):
        self.red.put(ROSTER, "<IHH", 0x54534F52, 1, 420)
        self.blue.put(ROSTER, "<IHHI", 0x54534F52, 2, 420, 0x12345678)
        for i in range(18):
            desktop = WorldConnection("127.0.0.1", self.port, "kanto", f"P{i}", 0,
                                      Path(self.temp.name) / f"desktop{i}.json")
            desktop.connect((1, 0, 4, 1, 37, 30 + i, 15, 1, 0))
            self.addCleanup(desktop.close)
        self.until(lambda: self.red.get(ROSTER + 8, "<B") == 20)
        self.assertEqual(self.blue.get(ROSTER + 8), 0x12345678)
        self.assertEqual(self.red.get(ROSTER + 192, "<B"), 1)
        self.assertEqual(len({self.red.get(ROSTER + 211 + i * 8, "<B") for i in range(19)}), 19)

    def test_presence_and_identity_resume(self):
        self.until(lambda: self.red.get(PRESENCE + 28, "<B") and self.blue.get(PRESENCE + 28, "<B"))
        original = json.loads(self.blue.identity.read_text())["playerId"]
        self.blue.put(PRESENCE + 21, "<B", 13)
        self.until(lambda: self.red.get(PRESENCE + 33, "<B") == 13)
        self.blue.bridge.firered_suspend()
        self.until(lambda: self.red.get(PRESENCE + 28, "<B") == 0)
        self.until(lambda: self.red.get(PRESENCE + 28, "<B") == 1)
        self.assertEqual(json.loads(self.blue.identity.read_text())["playerId"], original)

    def test_paused_menu_services_world_without_touching_ram(self):
        self.until(lambda: self.red.bridge.firered_peer_count() == 1)
        before = bytes(self.red.ram)
        self.blue.bridge.firered_disconnect()
        end = time.monotonic() + 3
        while time.monotonic() < end and self.red.bridge.firered_peer_count() != 0:
            self.red.bridge.firered_idle()
            time.sleep(.01)
        self.assertEqual(self.red.bridge.firered_peer_count(), 0)
        self.assertEqual(bytes(self.red.ram), before)
        self.assertEqual(self.red.status(), "Connected")
        self.red.frame()
        self.assertEqual(self.red.get(PRESENCE + 28, "<B"), 0)
        self.red.bridge.firered_suspend()
        self.red.bridge.firered_idle()
        self.assertEqual(self.red.bridge.firered_peer_count(), -1)

    def test_load_state_drops_stale_offer_and_offline_invite(self):
        self.until(lambda: self.red.get(PRESENCE + 36) != 0)
        self.red.command(1, self.red.get(PRESENCE + 36))
        self.until(lambda: self.blue.get(DIRECT + 24) == 1)
        remote = self.blue.get(PRESENCE + 36)
        self.blue.bridge.firered_reset(self.blue.ram, len(self.blue.ram))
        self.assertEqual(self.blue.get(DIRECT + 24), 0)
        self.assertEqual(self.blue.get(DIRECT + 28), 0)
        self.assertEqual(self.blue.get(PRESENCE + 28, "<B"), 0)
        self.blue.bridge.firered_disconnect()
        self.blue.command(1, remote)
        self.blue.frame()
        self.blue.start(self.port)
        self.until(lambda: self.blue.bridge.firered_peer_count() == 1)
        self.assertEqual(self.blue.get(DIRECT + 24), 0)

    def test_three_trainers_move_and_disconnect_in_one_world(self):
        self.until(lambda: self.red.get(PRESENCE + 33, "<B") == 12)
        desktop = WorldConnection("127.0.0.1", self.port, "kanto", "LEAF", 0,
                                  Path(self.temp.name) / "desktop.json")
        desktop.connect((1, 0, 4, 1, 37, 10, 15, 1, 0))
        self.addCleanup(desktop.close)
        self.until(lambda: all(p.bridge.firered_peer_count() == 2 for p in (self.red, self.blue)))
        self.assertEqual({self.red.get(PRESENCE + offset, "<B") for offset in (33, 45)}, {10, 12})
        self.blue.put(PRESENCE + 18, "<6B", 2, 4, 5, 6, 7, 3)
        self.until(lambda: self.red.get(PRESENCE + 31, "<B") == 4)
        self.assertEqual(bytes(self.red.ram[PRESENCE + 30:PRESENCE + 36]), bytes([2, 4, 5, 6, 7, 2]))
        self.blue.bridge.firered_disconnect()
        self.until(lambda: self.red.bridge.firered_peer_count() == 1)
        self.assertEqual(self.red.get(PRESENCE + 28, "<B"), 0)
        self.assertEqual(self.red.get(PRESENCE + 45, "<B"), 10)

    def test_direct_trade_first_phase_then_native_handoffs_and_cable_reset(self):
        self.until(lambda: self.red.get(PRESENCE + 36) != 0)
        self.red.command(2, self.red.get(PRESENCE + 36))
        self.until(lambda: self.blue.get(DIRECT + 24) == 1)
        token = self.blue.get(DIRECT + 28)
        self.blue.command(3, token)
        self.until(lambda: self.red.get(DIRECT + 24) == 2 and self.blue.get(DIRECT + 24) == 2)
        for core in (self.red, self.blue):
            core.join(1, 0x1133, token)
        self.until(lambda: all(core.get(LINK + 12) & 4 for core in (self.red, self.blue)))
        self.assertEqual(self.red.get(LINK + 18, "<B"), 0)
        for gen, link_type in ((2, 0x1122), (3, 0x1144)):
            for core in (self.red, self.blue):
                core.leave()
            self.until(lambda: all((core.get(LINK + 12) & 4) == 0 for core in (self.red, self.blue)))
            for core in (self.red, self.blue):
                core.join(gen, link_type)
            self.until(lambda: all(core.get(LINK + 12) & 4 for core in (self.red, self.blue)))
        for core, cmd in ((self.red, 0x2222), (self.blue, 0xCAFE)):
            core.put(LINK + 40, "<H", cmd)
            core.put(LINK + 20, "<I", 1)
        self.until(lambda: all(core.get(LINK + 28) == 1 for core in (self.red, self.blue)))
        for core in (self.red, self.blue):
            self.assertEqual(core.get(LINK + 296, "<H"), 0x2222)
            self.assertEqual(core.get(LINK + 312, "<H"), 0xCAFE)
        self.blue.bridge.firered_reset(self.blue.ram, len(self.blue.ram))
        self.assertTrue(self.blue.get(LINK + 12) & 8)
        self.red.put(LINK + 32, "<I", 1)
        self.until(lambda: self.red.get(LINK + 12) & 8)

    def test_existing_desktop_client_can_start_and_exchange_battle_frames(self):
        desktop = WorldConnection("127.0.0.1", self.port, "kanto", "LEAF", 0,
                                  Path(self.temp.name) / "desktop.json")
        desktop.connect((1, 0, 4, 1, 37, 10, 15, 1, 0))
        self.addCleanup(desktop.close)
        desktop._send({"type": "direct_invite", "target": json.loads(self.red.identity.read_text())["playerId"],
                       "activity": "battle"})
        self.until(lambda: self.red.get(DIRECT + 24) == 1)
        token = self.red.get(DIRECT + 28)
        self.red.command(3, token)
        self.until(lambda: self.red.get(DIRECT + 24) == 2)
        desktop.poll()
        self.assertEqual(desktop.direct_event[:3], (2, token, 1))
        desktop.request_link(0x2233, token)
        self.red.join(1, 0x2233, token)
        self.until(lambda: self.red.get(LINK + 12) & 4)
        desktop.poll()
        self.assertEqual(desktop.link_slot, 0)
        self.assertEqual(self.red.get(LINK + 18, "<B"), 1)
        desktop.send_link_frame(desktop.link_session_id, 1, [0x2222] + [0] * 7)
        self.red.put(LINK + 40, "<H", 0xCAFE)
        self.red.put(LINK + 20, "<I", 1)
        self.until(lambda: self.red.get(LINK + 28) == 1)
        desktop.poll()
        self.assertEqual(desktop.link_frames[0]["commands"][1][0], 0xCAFE)
        self.assertEqual(self.red.get(LINK + 296, "<H"), 0x2222)

    def test_battle_handoff_keeps_world_during_temporary_inactive_sprite(self):
        for core in (self.red, self.blue):
            core.join(1, 0x2233)
        self.until(lambda: all(core.get(LINK + 12) & 4 for core in (self.red, self.blue)))
        self.red.leave()
        self.red.put(PRESENCE + 16, "<B", 0)
        self.until(lambda: not self.blue.get(LINK + 12) & 4)
        self.assertEqual(self.red.status(), "Connected")
        self.assertEqual(self.blue.bridge.firered_peer_count(), 1)
        self.blue.leave()
        self.blue.frame()

        for core in (self.red, self.blue):
            core.join(2, 0x2211)
        self.until(lambda: all(core.get(LINK + 12) & 4 for core in (self.red, self.blue)))
        self.red.put(PRESENCE + 16, "<B", 1)
        for core, word in ((self.red, 0x123), (self.blue, 0x456)):
            core.put(LINK + 40, "<H", word)
            core.put(LINK + 20, "<I", 1)
        self.until(lambda: all(core.get(LINK + 28) == 1 for core in (self.red, self.blue)))
        self.assertEqual(self.red.get(LINK + 296 + 16 * self.blue.get(LINK + 18, "<B"), "<H"), 0x456)
        self.assertEqual(self.blue.get(LINK + 296 + 16 * self.red.get(LINK + 18, "<B"), "<H"), 0x123)

    def test_battle_backpressure_keeps_every_command_in_order(self):
        for core in (self.red, self.blue):
            core.join(1, 0x2211)
        self.until(lambda: all(core.get(LINK + 12) & 4 for core in (self.red, self.blue)))
        cores = (self.red, self.blue)
        red_slot = self.red.get(LINK + 18, "<B")
        received = ([], [])
        rounds = 96

        def advance(drain_red):
            for slot, core in enumerate(cores):
                tx, ack = core.get(LINK + 20), core.get(LINK + 24)
                while tx < rounds and tx - ack < 16:
                    core.put(LINK + 40 + (tx % 16) * 16, "<H", 1000 * (slot + 1) + tx)
                    tx += 1
                core.put(LINK + 20, "<I", tx)
                core.frame()
                self.assertEqual(core.status(), "Connected")
                self.assertTrue(core.get(LINK + 12) & 4)
                if slot == 0 and not drain_red:
                    continue
                rx, read = core.get(LINK + 28), core.get(LINK + 32)
                for cursor in range(read, rx):
                    offset = LINK + 296 + (cursor % 16) * 64
                    received[slot].append((core.get(offset + 16 * red_slot, "<H"),
                                           core.get(offset + 16 * (1 - red_slot), "<H")))
                core.put(LINK + 32, "<I", rx)

        # The core still generates packets, but temporarily stops reading them.
        until = time.monotonic() + 0.8
        while time.monotonic() < until:
            advance(drain_red=False)
            time.sleep(.003)
        self.assertEqual(self.red.get(LINK + 28), 16)
        self.assertLess(self.red.get(LINK + 24), rounds)

        until = time.monotonic() + 4
        while len(received[0]) < rounds or len(received[1]) < rounds:
            self.assertLess(time.monotonic(), until, "Cable failed to resume")
            advance(drain_red=True)
            time.sleep(.003)
        expected = [(1000 + i, 2000 + i) for i in range(rounds)]
        self.assertEqual(received, (expected, expected))

    def test_stock_rom_memory_is_untouched(self):
        self.blue.put(PRESENCE, "<I", 0)
        before = bytes(self.blue.ram)
        self.blue.frame()
        self.assertEqual(bytes(self.blue.ram), before)


if __name__ == "__main__":
    unittest.main()
