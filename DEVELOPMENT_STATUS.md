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
- The user confirmed that two separate mGBA instances can connect to the same local world server and that two players are present in the game.
- The user confirmed the GDB diagnostic passes all four EWRAM/mailbox read probes and the bridge resumes the game after attaching.
- The server now has a tested battle invitation/accept/decline negotiation foundation. This does not yet start a native Pokémon battle; the ROM link-battle transport adapter is still missing.

## Still to verify or implement

- Extended live movement/facing synchronisation and avatar stability over longer sessions.
- Four simultaneous mGBA instances.
- Map transitions, independent interiors, offline play, disconnect and reconnect in a live emulator.
- A friend connecting from another computer/network (the current server is localhost-only).
- Native FireRed link-battle transport and battle lifecycle.
- Atomic Pokémon trade protocol and native trade transport.
- Production internet security and deployment.
- Standalone Windows application with embedded mGBA.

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
5. Connect the new battle invitation broker to FireRed's native link-battle
   engine through a network transport adapter; implement battle lifecycle and
   disconnect recovery.
6. Implement atomic Pokémon trading sessions using FireRed's native trade flow.
7. Add authenticated/encrypted internet connectivity and deployment.
8. Build the standalone Windows application with mGBA embedded.
