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
3. Run the host-side checks with `python3 -m unittest discover -s netplay -v` (22 tests).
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

The expanded four-player ROM with mailbox protocol v2 has been built successfully
by GitHub Actions. The user confirmed that the previous two-remote-trainer build
boots in mGBA; the expanded build still needs a launch check and live multi-instance
presence test. Both modified C files do cross-compile to ARM7TDMI EABI
objects with Clang, and a targeted LLD smoke link verifies the 64-byte mailbox
at `0x0201C000`; these checks do not replace the full devkitARM ROM build and
live emulator test. Battles, trading, Pokémon
ownership synchronization, shared story state, and public-internet security
are not implemented. The GDB bridge is a temporary development adapter; the
intended finished product is a standalone Windows application with mGBA
embedded.
