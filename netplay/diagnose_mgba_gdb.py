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
    connect_failures = 0
    read_failures = 0

    for label, address, size in PROBES:
        client = None
        try:
            try:
                client = GDBRemote(HOST, PORT, timeout=TIMEOUT_SECONDS)
            except OSError as error:
                connect_failures += 1
                print(f"CONNECT FAIL  {label}: {type(error).__name__}: {error}")
                continue

            try:
                data = client.read_memory(address, size)
                print(f"PASS          {label}: 0x{address:08X} ({size} bytes) = {data.hex()}")
                passed += 1
            except Exception as error:
                read_failures += 1
                print(f"READ FAIL     {label}: {type(error).__name__}: {error}")
        finally:
            if client is not None:
                client.close()
        # Give mGBA's single-client GDB stub time to observe the disconnect
        # before opening the next diagnostic connection.
        time.sleep(0.5)

    print(f"\nResult: {passed}/{len(PROBES)} probes passed; "
          f"{connect_failures} TCP connection failures; {read_failures} read/protocol failures.")
    if passed == len(PROBES):
        print("The GDB memory-read path is responding. The bridge failure needs a different diagnosis.")
        return 0
    if connect_failures == len(PROBES):
        print("No TCP connection to 127.0.0.1:2345 was established.")
        print("Open mGBA > Tools > GDB and start its server on port 2345, then rerun this test.")
        print("The separate world server on port 8765 does not replace the mGBA GDB server.")
    elif connect_failures:
        print("The GDB listener was intermittently reachable. Check its status and whether another client is connected.")
    elif read_failures:
        print("TCP connections succeeded, but mGBA did not complete the GDB memory-read protocol.")
        print("Check that Tools > GDB is active on 127.0.0.1:2345 and that no other GDB client is connected.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
