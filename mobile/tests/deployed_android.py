"""Check the new iOS bridge against the separately built Android release bridge."""
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import test_bridge
from test_bridge import PRESENCE, LINK, DIRECT
from mixed_cores import MixedCoreTests


class AndroidCrossplay(MixedCoreTests):
    def make_core(self, name, x):
        if name == "BLUE":
            # Core copies the library into its own independent temp file.
            with patch.object(test_bridge, "BRIDGE", Path(os.environ["ANDROID_SO"])):
                return super().make_core(name, x)
        return super().make_core(name, x)

    def test_battle_invitation_lobby_and_ring_wrap(self):
        ios, android = self.red, self.blue
        players = (android, ios)
        self.until(lambda: android.get(PRESENCE + 36) != 0)
        android.command(1, android.get(PRESENCE + 36))
        self.until(lambda: ios.get(DIRECT + 24) == 1)
        token = ios.get(DIRECT + 28)
        ios.command(3, token)
        self.until(lambda: all(p.get(DIRECT + 24) == 2 for p in players))
        for generation, kind, invitation in ((1, 0x2233, token), (2, 0x2211, 0)):
            for p in players:
                p.join(generation, kind, invitation)
            self.until(lambda: all(p.get(LINK + 12) & 4 for p in players))
            self.assertEqual(android.get(LINK + 18, "<B"), 0)
            self.assertEqual(ios.get(LINK + 18, "<B"), 1)
            # Fill and consume all 16 slots each time. Validate both directions.
            for start in range(0, 256, 16):
                stop = start + 16
                for sender, base in ((android, 0x1000), (ios, 0x8000)):
                    for i in range(16):
                        sender.put(LINK + 40 + i * 16, "<H", base + start + i)
                    sender.put(LINK + 20, "<I", stop)
                self.until(lambda: all(p.get(LINK + 28) == stop for p in players))
                for p in players:
                    for i in range(16):
                        self.assertEqual(p.get(LINK + 296 + i * 64, "<H"), 0x1000 + start + i)
                        self.assertEqual(p.get(LINK + 312 + i * 64, "<H"), 0x8000 + start + i)
                    p.put(LINK + 32, "<I", stop)
            for p in players:
                p.leave()
            self.until(lambda: all((p.get(LINK + 12) & 4) == 0 for p in players))
        self.assertEqual(ios.status(), "Connected")

    def test_pause_beyond_world_idle_timeout(self):
        self.until(lambda: self.red.get(PRESENCE + 28, "<B") == 1)

        def identities():
            return [json.loads(p.identity.read_text())["playerId"] for p in (self.red, self.blue)]

        original = identities()
        before = bytes(self.red.ram)
        deadline = time.monotonic() + 33
        while time.monotonic() < deadline:
            self.blue.frame()
            self.red.bridge.firered_idle()
            self.assertEqual(self.blue.get(PRESENCE + 28, "<B"), 1)
            self.assertEqual(self.red.bridge.firered_peer_count(), 1)
            time.sleep(.45)
        self.assertEqual(before, bytes(self.red.ram))
        self.red.frame()
        self.assertEqual(self.red.status(), "Connected")
        self.assertEqual(identities(), original)


if __name__ == "__main__":
    # The older Android library predates the iOS menu and peer-count functions.
    # Reuse only shared-ABI cases, so an old library is a real compatibility test.
    tests = ("test_presence_and_identity_resume",
             "test_existing_desktop_client_can_start_and_exchange_battle_frames",
             "test_direct_trade_first_phase_then_native_handoffs_and_cable_reset",
             "test_battle_invitation_lobby_and_ring_wrap", "test_pause_beyond_world_idle_timeout")
    suite = unittest.TestSuite(AndroidCrossplay(name) for name in tests)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise SystemExit(1)
