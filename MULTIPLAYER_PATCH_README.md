# FireRed multiplayer integration patch (development only)

This ZIP is an overlay patch for the `pret/pokefirered` source repository. It
is not a compiled ROM or playable Windows application.

## Apply it

1. Start from a clean checkout of `https://github.com/pret/pokefirered` on its
   `master` branch. The source files used for this patch were checked against
   the repository's `master` versions on 10 December 2026.
2. Extract this ZIP into the repository root, preserving the `.github/`,
   `include/`, `src/`, and `netplay/` folders, and allow it to replace the two
   modified files (`include/overworld.h` and `src/overworld.c`).
3. Run the host-side checks with `python3 -m unittest discover -s netplay -v`.
4. The server releases idle clients after 30 seconds without traffic; the desktop bridge sends a heartbeat every five seconds.
5. Optionally run `./netplay/arm_smoke.sh` on a machine with Clang, LLD, and `nm` to cross-compile both modified C files for ARM7TDMI and verify the mailbox section layout.
6. Build locally using the toolchain described in `INSTALL.md`, with
   `make firered_modern -j2`, or push the patched source to GitHub and run the
   included **FireRed Multiplayer Build** workflow. The workflow installs the
   ARM toolchain, runs the tests, builds the ROM, verifies the mailbox address,
   and uploads the `.gba` and `.map` files as an artifact.
7. Follow `netplay/README.md` for the development server and mGBA GDB bridge.

## What's included

- A fixed-layout 64-byte EWRAM mailbox in `include/netplay.h` and
  `src/netplay.c`.
- An overworld callback that publishes local trainer position and updates three
  remote trainers. Netplay pauses while FireRed's native link-player slots are
  occupied, and remote avatars are recreated cleanly after map transitions.
- Reuse of FireRed's existing linked-player avatar graphics and a 16-frame
  movement animation. Movement direction is inferred from the tile delta, so
  turning while walking does not cause a visual teleport.
- A four-player TCP presence server with SQLite-backed identity/location
  persistence, heartbeat-based last-seen updates, and stale-connection cleanup.
- A development bridge that uses mGBA's local GDB server to read/write the
  mailbox, plus host-side tests. Coalesced server messages are retained and
  consumed after the welcome handshake.
- A GitHub Actions workflow to run tests and produce a development ROM build.
- Twenty-two host-side server, bridge, and mailbox tests, including a four-client end-to-end mailbox simulation and stale resume-token recovery.
- Ignore rules for local SQLite world data and trainer resume-token files.

## Current limitations

The user has confirmed that two independent mGBA instances on one PC connect
to the same local world server and both trainers appear. The
`multiplayer/phase-2-link-sessions` branch adds an experimental native Cable
Club transport: a separate EWRAM link mailbox, a ROM-side adapter around
FireRed's existing link command queues, server-side matching by native link
type, and ordered full-frame relay for two-player and four-player sessions.
These changes now pass the full ARM ROM build and linker-map verification,
including the compact 1,320-byte link mailbox. The user has not yet run the
new Cable Club battle/trade build in mGBA. A working presence test and passing
host tests do not establish that native battles or trades are complete.
Pokémon ownership synchronization, shared story state, and public-internet
security remain outside the current implementation. The GDB bridge is a
temporary development adapter; the intended finished product is a standalone
Windows application with mGBA embedded.
