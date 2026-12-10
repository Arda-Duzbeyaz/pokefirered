# FireRed multiplayer prototype

This is the first online-presence slice for the Arda FireRed fork. Each player
runs an independent FireRed game and save. A small TCP server relays trainer
identity and overworld position; it does not run the cartridges in frame
lockstep or own game progression.

## Current implementation

- Four-player world cap: one local trainer plus three remote trainer slots.
- SQLite-backed trainer identity and last-known map position.
- Resume tokens, reconnect after disconnect/server restart, five-second
  heartbeats, and 30-second idle-session cleanup.
- FireRed publishes the local trainer state through a 64-byte EWRAM mailbox.
- The desktop bridge reads/writes that mailbox through mGBA 0.10.x's local GDB
  Remote Serial Protocol server. It sends the GDB continue command immediately
  after attaching, because mGBA pauses emulation when a debugger connects.
- Three remote avatars reuse FireRed's linked-trainer graphics and movement
  animation.
- Remote avatars are shown only when the remote and local trainer have the same
  FireRed map group and map number.
- A compact, versioned EWRAM mailbox, `gNetplayLinkMailbox`, carries native
  eight-word FireRed link command frames between the ROM and desktop bridge.
  Its session-generation counter distinguishes successive Cable Club activities.
- The server brokers Cable Club sessions by native FireRed link type. Trade,
  standard battle, single battle, and double battle sessions require two
  matching players; multi battle requires four.
- The server aligns each player's frame sequence and broadcasts a complete
  player-slot-ordered cable frame only after every session participant has
  supplied that sequence. The ROM adapter feeds those frames into FireRed's
  existing link receive queue.
- The bridge toggles a liveness bit in the link mailbox on every successful
  poll and waits for the ROM's local-sprite READY bit before advertising a
  trainer to the server. The ROM clears stale local presence until its current
  trainer sprite exists, hides stale remote avatars when the heartbeat stops,
  and waits for a short map-start grace period before creating remote sprites.
- Presence and link mailbox protocol versions are bumped when these runtime
  semantics change. Loading a save-state from the previous build therefore
  forces a clean mailbox/trainer-tracking reset, and an older bridge is rejected
  rather than silently running with incompatible heartbeat behaviour.
- Overworld avatar updates pause while FireRed's native link session is open,
  so the online layer cannot compete with the native link system for its shared
  player-object slots.

The native link transport is experimental. Once a session is ready, the
bridge prints two-second Cable Club transport counters, separates idle frames
from non-empty received frames, and reports per-slot native command counts
(`LINK_TYPE`, `BLOCK_INIT`, `BLOCK_CONT`, and others). These diagnostics help
show whether a freeze is before the player-data handshake, during block transfer,
or after the game receives the commands. A successful session handshake and
frame relay are not yet proof that the in-game battle or trade flow is fully
working; those still require live Cable Club tests. If the world connection drops
during a link session, the bridge marks that session failed so FireRed exits
the link activity cleanly; players must reconnect and re-enter the Cable Club
rather than resuming a battle mid-stream.

## Independent play and interiors

Every player keeps their own local save, party, badges, inventory, and story
flags. The multiplayer server does not pause or gate an individual save. A
player can continue playing normally when friends are offline or when the
server is not running.

Each game instance performs its own map transitions and scripts. A player
entering a gym or building does not make another player wait: a trainer on a
different map is hidden from the local view, and each player can complete that
interior independently. If two players happen to be in the same map, their
avatars can appear together.

The user has confirmed that two independent mGBA instances on one PC can
connect to the same local world and see both trainers. Movement, longer-session
reconnect, four-instance play, and Cable Club battle/trade sessions still need
live validation. Shared Pokémon ownership, shared story flags, shared
inventory, and authoritative collision handling are not part of the current
independent-save design.

## Windows quick start

See [WINDOWS_QUICK_START.md](../WINDOWS_QUICK_START.md). The build artifact is
intended to contain:

- `pokefirered_modern.gba`
- `pokefirered_modern.map`
- `netplay/server.py` and `netplay/gdb_bridge.py`
- `netplay/start-server.ps1` and `netplay/start-bridge.ps1`
- `netplay/start-server.bat` and `netplay/start-bridge.bat` for double-click startup

The Windows helpers start the local world server and connect an mGBA instance
to it. The GDB server must remain bound to `127.0.0.1`.

## Manual server and bridge commands

From the repository/build-package root:

```sh
python3 netplay/server.py --host 127.0.0.1 --port 8765 --db kanto-world.sqlite3
```

In mGBA, load the modified ROM and start **Tools → GDB** on
`127.0.0.1:2345`. In another terminal:

```sh
python3 netplay/gdb_bridge.py \
  --map-file pokefirered_modern.map \
  --world-host 127.0.0.1 \
  --trainer-name ARDA \
  --gender 0
```

Use `--gender 1` for the female avatar. The bridge stores a private resume
token in the user's identity JSON file. Keep that file to reconnect as the same
trainer.

For a second mGBA instance on the same computer, start its GDB server on a
different local port (for example 2346) and use `--gdb-port 2346` plus a
different identity file. Each instance needs its own game save.

## Diagnose mGBA GDB memory reads

If a bridge build connects to mGBA but memory reads time out, stop the bridge
with Ctrl+C while leaving mGBA and the world server running. Double-click
`netplay/diagnose-mgba-gdb.bat`. The diagnostic uses one GDB connection and
sends the continue command before its four read-only probes. This matters
because mGBA pauses emulation when a GDB debugger attaches. Share the full
output so the first failing address/size can be isolated.

## Network security

The current world server protocol is an unauthenticated, unencrypted
development protocol. It is suitable only for localhost or a trusted LAN.
Do not port-forward TCP 8765 or expose it directly to the public internet.
The mGBA GDB server is local-only and must never be exposed to a network.

Before remote friends connect over the public internet, the server needs secure
transport, account/session hardening, abuse/rate controls, and a deployment
strategy. A private encrypted network can be considered for an interim test,
but it does not replace production hardening.

## Validation status

- The user has confirmed two local mGBA instances connect to the same world
  server and both trainers appear.
- Host-side tests cover the world server, Cable Club matchmaking/frame
  reassembly, GDB bridge, and the two EWRAM mailbox layouts.
- The phase-2 build must pass CI checks for both mailbox symbols before the
  updated ROM is handed out.
- Battles, trades, movement under sustained play, and four-player sessions
  still require live emulator testing.

## Next engineering gates

1. Validate movement, map transitions, disconnect, and reconnect during longer
   two-instance sessions.
2. Validate Cable Club battle and trade sessions using the native FireRed link
   frame adapter; fix any compatibility issues in the ROM-side queue handling.
3. Verify four-player multi battles and four-player trade-room behaviour.
4. Add secure remote-hosting for friends on different networks.
5. Build the standalone Windows client by embedding mGBA and replacing the
   temporary GDB bridge with an in-process memory/link adapter.
