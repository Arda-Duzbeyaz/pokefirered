# FireRed multiplayer prototype

This folder now contains three development pieces:

1. `server.py` — a small three-player world/presence server with SQLite-backed
   trainer identities and last-known locations. Idle connections are released
   after 30 seconds without a client message; the bridge sends a heartbeat every
   five seconds and the server updates `last_seen` on each heartbeat.
2. `src/netplay.c` / `include/netplay.h` — a fixed-layout EWRAM mailbox in the
   FireRed game. The overworld loop publishes the local trainer state and
   consumes two remote trainer states.
3. `gdb_bridge.py` — a desktop-side development adapter that connects the
   mailbox to mGBA's local GDB server and relays positions to `server.py`.

The ROM integration reuses FireRed's existing linked-trainer sprite creation
and graphics. It uses two link-player object slots for the two remote trainers;
the local trainer remains the normal saved-game avatar. Netplay updates pause
while FireRed's native Link/Union Room system owns those slots, and remote
avatars are recreated at the destination after map transitions.

## Current scope

- Up to three trainers can occupy one named world.
- Each trainer has an independent FireRed game instance and local save.
- Trainer identity and last-known map/position are persisted by the server.
- The server relays map, tile position, facing and gender.
- Remote trainers are shown only when they are on the same map as the local
  trainer. Map transitions are handled by hiding/removing trainers on other
  maps and spawning them when they return to the same map.
- The ROM mailbox is a 52-byte EWRAM structure with sequence counters to avoid
  reading partially updated state.

Not implemented yet: battles, trading, shared Pokémon ownership, server-side
collision validation, shared story flags, shared inventory, public account
security, TLS, NAT traversal, or a finished standalone Windows launcher. Saves
remain local to each player. The TCP world server is for development on
localhost or a trusted LAN only; do not expose it directly to the public
internet.

## Run the local world server

From the repository root:

```sh
python3 netplay/server.py --host 127.0.0.1 --port 8765 --db kanto-world.sqlite3
```

For a trusted local network test, bind the server to the host computer's LAN
interface (or `0.0.0.0`) and use that computer's LAN address as `--world-host`
on each client. Public internet hosting needs transport security and account
hardening first.

## Build requirements

The supplied FireRed decompilation requires the toolchain described in
`INSTALL.md`. A normal build needs `agbcc` plus ARM binutils; a modern build
needs devkitARM. The modified ROM should be built with its linker map file so
the bridge can locate `gNetplayMailbox`.

The current development environment does not yet have the ARM cross-toolchain,
so a ROM build and in-emulator test have not been completed. The patch includes
a GitHub Actions workflow that provisions the toolchain, builds the modern ROM,
and uploads the ROM and linker map as an artifact.

## Development bridge with mGBA 0.10.x

This is a temporary integration adapter, not the final user-facing Windows
application. It uses mGBA's local GDB Remote Serial Protocol to read/write the
mailbox while the emulator runs.

1. Build the modified FireRed ROM and retain `pokefirered.map`.
2. Start the world server using the command above.
3. Load the modified ROM in mGBA.
4. In mGBA, open **Tools → GDB** (or the GDB server window in your build), keep
   the local bind address at `127.0.0.1`, and start the server on port `2345`.
5. Run the bridge from the repository root:

   ```sh
   python3 netplay/gdb_bridge.py \
     --map-file pokefirered.map \
     --world-host 127.0.0.1 \
     --trainer-name ASH \
     --gender 0
   ```

   Use `--gender 1` for the female avatar. The bridge stores a private resume
   token in `~/.firered-netplay-identity.json` so the same trainer can reconnect.

For multiple game instances on one development PC, start a separate mGBA GDB
server on a different local port for each instance (for example 2345, 2346,
2347) and pass the matching `--gdb-port` to each bridge. Each instance must
have its own identity file and trainer name.

The GDB server is intentionally local-only and unauthenticated. Do not bind it
to a public interface or forward port 2345 through a router.

## Tests

From the repository root:

```sh
python3 -m unittest discover -s netplay -v
```

The test suite currently has 22 host-side tests. It covers the three-player
world server, the bridge client against a live local server, reconnect
persistence, movement relay, coalesced welcome/notification messages, mailbox
layout and sequence protocol, GDB packet framing (including no-ack mode),
map-symbol lookup, and stale resume-token recovery. These
tests do not replace an ARM ROM build or a real three-instance emulator test.
