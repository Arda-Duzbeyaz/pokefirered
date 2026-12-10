# Development status — FireRed multiplayer prototype

Updated: 10 December 2026

## Completed and locally verified

- FireRed decompilation source overlay for the first overworld-presence slice.
- 52-byte EWRAM mailbox contract shared by ROM and desktop bridge.
- Two remote trainer slots using FireRed's linked-player avatar graphics.
- Native link/Union Room avatar slots are protected from netplay updates.
- Remote avatars are recreated at the correct coordinates after map transitions.
- Three-player TCP presence server with SQLite-backed trainer identities and last-known positions.
- Reconnect tokens, heartbeat updates, 30-second idle-session cleanup, and per-world three-player cap.
- mGBA GDB Remote Serial Protocol bridge for mailbox reads/writes.
- **22/22 Python host-side tests pass**, including a three-client end-to-end simulation and recovery from a stale saved resume token.
- Both modified C translation units pass host-GCC GNU89 syntax-only checks. The full overworld translation unit emits only expected host pointer-width warnings.
- Both modified C translation units cross-compile to ARM7TDMI EABI object files with Clang 17.
- A targeted LLD smoke link confirms `gNetplayMailbox` is exactly 52 bytes at EWRAM address `0x0201C000`.

## Not yet verified

- The complete modified FireRed ROM has **not** been built with the project's full devkitARM/GNU toolchain.
- The ROM has **not** been loaded into mGBA with the bridge attached.
- The two remote trainer sprites have **not** been visually tested in-game.
- No battles, trading, shared Pokémon ownership, shared story state, public internet hosting, or Windows standalone launcher are implemented yet.

## Build blocker in this environment

A direct `make firered_modern -j2` attempt reaches the compilation stage but stops because `arm-none-eabi-gcc`, `arm-none-eabi-cpp`, and `arm-none-eabi-as` are not installed. The two modified C translation units have been compiled individually for ARM7TDMI with Clang, and the mailbox section was smoke-linked at its expected EWRAM address; neither check substitutes for a full ROM link. Package-network access is unavailable in this environment.

The included GitHub Actions workflow installs the ARM toolchain, runs the 22 host tests and C syntax checks, builds `pokefirered_modern.gba`, verifies the mailbox address, and uploads the ROM and linker map as workflow artifacts. It has not been run: the connected GitHub account has read-only permission on `pret/pokefirered`, so changes cannot be pushed to that upstream repository. The workflow must be run from a personal fork or another repository containing the overlay.

## Next gates

1. Run the included GitHub Actions workflow in a fork/personal copy of `pret/pokefirered`.
2. Fix any ARM compiler or linker errors revealed by the first target build.
3. Verify the mailbox symbol and exact address from the linker map.
4. Test the bridge against a live mGBA GDB server.
5. Verify two remote trainers appear and move correctly in a real map.
6. Only after overworld presence is stable, add player battles, trading, and later the embedded-mGBA Windows launcher.
