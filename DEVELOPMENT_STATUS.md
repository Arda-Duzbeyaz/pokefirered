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
- The user confirmed that two separate mGBA instances on the same PC connect
  to the same local world server and that both trainers are present in the
  shared world.
- The user has also confirmed the bridge no longer freezes the overworld when
  it attaches to mGBA's GDB server.
- A second EWRAM mailbox and ROM-side adapter have been added on
  `multiplayer/phase-2-link-sessions` to carry native FireRed link command
  frames without replacing the original battle/trade rules.
- The phase-2 server broker matches Cable Club participants by native link type,
  supports two-player trade/battle sessions and four-player multi-battle
  sessions, and reassembles each complete serial frame before relaying it.
- The phase-2 ROM build now passes GitHub Actions, including the native link
  mailbox EWRAM map check. Live Cable Club battle/trade sessions still need
  validation in mGBA.

## Not yet verified in a live multiplayer session

- Continuous movement/facing synchronisation, map transitions, and reconnect
  across a longer live session.
- Native Cable Club battle and trade flows using the new link-frame transport.
- Four simultaneous mGBA instances and four-player multi battles.
- A friend connecting from another computer/network over a secure connection.

Passing host tests and building the ROM are not substitutes for this runtime
test.

## Not implemented yet

- End-to-end player battles and Pokémon trades are not yet runtime-verified.
  The native link transport is under development.
- Shared Pokémon ownership, inventory, or story flags (these are intentionally
  not shared in the current independent-save design).
- Production public-internet security and deployment.
- Standalone Windows application with embedded mGBA.

## Next gates

1. Complete CI validation of both EWRAM mailboxes and the ROM-side link adapter.
2. Test Cable Club battle and trade sessions between two local mGBA instances.
3. Verify disconnect handling, frame ordering, and returning safely to normal play.
4. Complete four-instance multi-battle and trade testing.
5. Add secure remote connectivity for friends on different networks.
6. Build the standalone Windows application with mGBA embedded.
