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

This is presence/overworld multiplayer only. Battles, trading, shared Pokémon
ownership, shared story flags, shared inventory, and authoritative collision
handling are not implemented yet.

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

- 22/22 Python host-side server, bridge, and mailbox tests pass.
- GitHub Actions successfully built `pokefirered_modern.gba`, verified
  `gNetplayMailbox` in EWRAM, and uploaded the ROM and linker map.
- The user has confirmed the ROM starts and runs without crashing in mGBA.
- A live two-instance mGBA bridge test is still required. Passing unit tests and
  compiling the ROM do not prove that two real game instances can see and move
  around each other.

## Next engineering gates

1. Complete the live two-instance mGBA presence test, including movement,
   facing, map transitions, disconnect, and reconnect.
2. Add a safe remote-hosting option for friends on different networks.
3. Implement player challenge/invitation and battle-session handoff using
   FireRed's existing link-battle engine with a network transport adapter.
4. Implement trading as a separate negotiated session using FireRed's existing
   trade flow, with explicit confirmation and disconnect recovery.
5. Build the standalone Windows client by embedding mGBA and replacing the
   temporary GDB bridge with an in-process memory/link adapter.
