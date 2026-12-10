# FireRed source integration status

## Architecture

Use one independent FireRed game instance and one local save per player. A
small world server owns online presence and distributes the other trainers'
current map positions. It does not run all three cartridges in frame lockstep.
This fits the persistent-world requirement: each player can continue their own
save while a friend is offline, then reconnect with the same trainer identity.

The first implementation slice is a server plus a ROM/desktop mailbox. The
server stores identity and last-known map location. The ROM keeps its own local
trainer and save, and renders two remote trainers using FireRed's linked-trainer
avatar system.

## Existing FireRed code reused

- `include/overworld.h` defines `struct LinkPlayerObjectEvent` and reserves
  four linked-player object slots.
- `src/overworld.c` already implements linked-player object creation, sprite
  graphics, facing and movement support.
- `SpawnLinkPlayerObjectEvent` and `CreateLinkPlayerSprite` are reused through
  new public wrappers for two remote trainers.
- `CB1_Overworld` is the normal overworld callback. It calls `Netplay_Update`
  after local player input, but only when the native link-player system is not
  occupying the linked-avatar slots.
- `src/netplay.c` publishes the local trainer state and consumes remote states
  through a fixed 52-byte EWRAM mailbox.

## Desktop bridge

`netplay/gdb_bridge.py` is a temporary development bridge. It connects to the
mGBA GDB server on loopback, reads the mailbox using the map-file symbol
address, sends local movement to `server.py`, and writes remote snapshots back
to the ROM. The final Windows application should embed mGBA and use its
in-process memory bus rather than requiring a visible emulator or GDB server.

## Build and validation status

- All 22 host-side server and bridge/mailbox tests pass, including a three-client
end-to-end server-to-mailbox simulation.
- `src/netplay.c` passes a host-GCC C89 syntax-only check using the repository
  headers.
- `src/overworld.c` passes a host-GCC C89 syntax-only check; host-only pointer
  size warnings are expected because this is GBA-target code.
- Remote walking now infers its movement direction from the tile delta rather
  than assuming the trainer's final facing is the direction travelled.
- The bridge preserves coalesced TCP messages, retries world-server startup,
  detects a changed local state even if the GBA sequence counter resets, and
  handles both acknowledgement and no-ack GDB packet modes.
- A GitHub Actions workflow is included to install the ARM toolchain, run
  host checks, build a modern ROM, and upload the ROM plus linker map.
- Both modified C translation units now also cross-compile to ARM7TDMI EABI
objects with Clang 17. A small LLD smoke link confirms `gNetplayMailbox` is
52 bytes at EWRAM address `0x0201C000`. This is a targeted object/link-layout
check, not a full ROM build.
- A full FireRed ROM build has not completed in this environment. Running
  `make firered_modern -j2` stops immediately because `arm-none-eabi-gcc`,
  `arm-none-eabi-cpp`, and the ARM binutils are absent. Installing packages
  is not currently possible because outbound package-network access times out.
  The included GitHub Actions workflow is the next route to an ARM-target build.
- No mGBA runtime test has yet been performed. The GDB bridge has a mocked RSP
  round-trip test, not a live emulator test.

## Next engineering gates

1. Provision the documented ARM toolchain and build an unmodified FireRed
   baseline.
2. Build the modified ROM and confirm the linker map contains
   `gNetplayMailbox` in EWRAM.
3. Test GDB memory reads/writes against a running mGBA instance.
4. Verify one local trainer's coordinates reach the server and two remote
   trainers appear in the same map.
5. Test map transitions, disconnect/reconnect, sprite capacity and save
   isolation with three emulator instances.
6. Replace the temporary GDB adapter with an embedded mGBA core in the
   standalone Windows launcher.

Battles, trading, Pokémon ownership synchronization, shared story state and
public-internet security are later milestones. Existing FireRed link battle
and trade code can be reused, but those flows need a separate session handoff
once overworld presence is stable.
