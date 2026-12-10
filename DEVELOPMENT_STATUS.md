# Development status — FireRed multiplayer prototype

Updated: 10 December 2026

## Verified

- The multiplayer overlay is committed on
  `multiplayer/online-foundation`.
- The 64-byte EWRAM mailbox is shared by the ROM and desktop bridge.
- The game has three remote trainer slots using FireRed's linked-player avatar
  graphics and movement animation.
- The overworld publishes local trainer map, tile position, facing, and gender.
- Remote avatars are shown only on the same map group/map number as the local
  player, allowing each save to enter gyms/buildings independently.
- The TCP world server supports up to four players total, SQLite-backed
  trainer identities, resume tokens, heartbeats, and reconnect after a server
  restart.
- The mGBA GDB bridge reads and writes the mailbox and reconnects the world
  connection after network interruptions.
- **22/22 Python host-side tests pass.**
- GitHub Actions successfully built `pokefirered_modern.gba`, verified
  `gNetplayMailbox` in EWRAM, and uploaded the ROM and linker map.
- The user confirmed the previous two-remote-trainer prototype starts and runs in mGBA without crashing.
- The expanded four-player mailbox-v2 ROM has now compiled successfully and is packaged with the server, bridge, and Windows setup guide; the user still needs to launch this newer build.
- Windows PowerShell helpers and a quick-start guide are being added for the
  first real multi-instance test.

## Not yet verified in a live multiplayer session

- Two real mGBA instances connected to the same server.
- Remote trainer sprites appearing in the same map.
- Movement and facing synchronisation in live gameplay.
- Map transitions, independent interiors, and reconnect in a live emulator.
- A friend connecting from another computer/network.

Passing host tests and building the ROM are not substitutes for this runtime
test.

## Not implemented yet

- Player-to-player battles.
- Pokémon trading.
- Shared Pokémon ownership, inventory, or story flags (these are intentionally
  not shared in the current independent-save design).
- Production public-internet security and deployment.
- Standalone Windows application with embedded mGBA.

## Next gates

1. Package the ROM, linker map, Python server/bridge, and Windows helpers into
   one easy-to-extract build artifact.
2. Complete a two-instance mGBA local test and fix any runtime problems.
3. Complete a four-instance test and verify offline play, map transitions,
   and reconnect.
4. Add secure remote connectivity for friends on different networks.
5. Implement battle sessions using FireRed's native link-battle engine with a
   network transport adapter.
6. Implement atomic Pokémon trading sessions.
7. Build the standalone Windows application with mGBA embedded.
