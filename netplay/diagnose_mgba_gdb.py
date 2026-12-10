#!/usr/bin/env python3
"""Safely probe mGBA GDB memory reads without leaving the game paused."""
from __future__ import annotations

from gdb_bridge import GDBRemote

HOST = "127.0.0.1"
PORT = 2345
TIMEOUT_SECONDS = 3.0

PROBES = (
    ("EWRAM base, 4 bytes", 0x02000000, 4),
    ("FireRed mailbox, 4 bytes", 0x020397E8, 4),
    ("FireRed mailbox, 16 bytes", 0x020397E8, 16),
    ("FireRed mailbox, 64 bytes", 0x020397E8, 64),
)


def main() -> int:
    print(f"Testing mGBA GDB at {HOST}:{PORT}")
    print("Read-only memory probes; no game memory is changed.")
    print("Using one GDB session so mGBA is attached/resumed only once.\n")

    client = None
    passed = 0
    try:
        try:
            client = GDBRemote(HOST, PORT, timeout=TIMEOUT_SECONDS)
        except OSError as error:
            print(f"CONNECT FAIL: {type(error).__name__}: {error}")
            print("Check mGBA > Tools > GDB. It must show Stop, port 2345, address 127.0.0.1.")
            return 1

        print("TCP connection established.")
        try:
            client.resume()
        except Exception as error:
            print(f"RESUME FAIL: {type(error).__name__}: {error}")
            print("mGBA did not acknowledge the GDB continue command.")
            return 1
        print("Sent GDB continue; the game should remain playable during these reads.\n")

        for label, address, size in PROBES:
            try:
                data = client.read_memory(address, size)
            except Exception as error:
                print(f"READ FAIL  {label}: {type(error).__name__}: {error}")
                print("Stopping after the first failed read to avoid leaving a half-finished GDB exchange.")
                break
            print(f"PASS       {label}: 0x{address:08X} ({size} bytes) = {data.hex()}")
            passed += 1
    finally:
        if client is not None:
            client.close()

    print(f"\nResult: {passed}/{len(PROBES)} probes passed.")
    if passed == len(PROBES):
        print("All test reads succeeded. The mailbox read path is responding.")
        return 0
    if passed == 1:
        print("Basic EWRAM is readable, but the FireRed mailbox address/size still fails.")
        print("The next step is to verify the mailbox symbol address from this ROM's matching .map file.")
    elif passed == 0:
        print("No memory read completed. Check the GDB listener and share this full output.")
    else:
        print("Some reads succeeded; the first failing mailbox read is the useful result.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
