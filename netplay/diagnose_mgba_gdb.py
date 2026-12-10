#!/usr/bin/env python3
"""Safely probe mGBA's local GDB memory-read path without writing emulator memory."""
from __future__ import annotations

import time

from gdb_bridge import GDBRemote

HOST = "127.0.0.1"
PORT = 2345
TIMEOUT_SECONDS = 2.0

PROBES = (
    ("EWRAM base, 4 bytes", 0x02000000, 4),
    ("FireRed mailbox, 4 bytes", 0x020397E8, 4),
    ("FireRed mailbox, 16 bytes", 0x020397E8, 16),
    ("FireRed mailbox, 64 bytes", 0x020397E8, 64),
)


def main() -> int:
    print(f"Testing mGBA GDB at {HOST}:{PORT}")
    print("These are read-only memory probes; no game memory is changed.")
    print("Keep mGBA running with the FireRed game loaded.\n")
    passed = 0

    for label, address, size in PROBES:
        client = None
        try:
            client = GDBRemote(HOST, PORT, timeout=TIMEOUT_SECONDS)
            data = client.read_memory(address, size)
            print(f"PASS  {label}: 0x{address:08X} ({size} bytes) = {data.hex()}")
            passed += 1
        except Exception as error:
            print(f"FAIL  {label}: {type(error).__name__}: {error}")
        finally:
            if client is not None:
                client.close()
        # Give mGBA's single-client GDB stub time to observe the disconnect
        # before opening the next diagnostic connection.
        time.sleep(0.5)

    print(f"\nResult: {passed}/{len(PROBES)} probes passed.")
    if passed == len(PROBES):
        print("The GDB memory-read path is responding. The bridge failure needs a different diagnosis.")
        return 0
    if passed == 0:
        print("mGBA accepts TCP connections but did not answer any memory-read probe.")
        print("Check that Tools > GDB is active on 127.0.0.1:2345, and that no other GDB client is connected.")
    elif passed == 1:
        print("The EWRAM base works, but the mailbox address does not. This points to an address/range-specific mGBA read problem.")
    else:
        print("Some mailbox read sizes work and others fail. The bridge can be changed to use the working chunk size.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
