# FireRed multiplayer

Each player runs an independent FireRed game and save. A small TCP server
relays overworld position and the native Cable Club commands. Progress is
saved locally by each player's game.

## Current implementation

- Twenty-player worlds with separate game saves, persistent trainer identities,
  map-specific visibility and automatic bridge reconnect.
- Name tags and distinct cap and jacket combinations identify nearby trainers.
  The top-left count includes you and everyone else in the world, even
  when you are watching a fight. START → WATCH shows
  current battle information across maps. Left and Right switch feeds and
  B exits. Keep the ROM, server and every bridge up to date.
- Online trainer sprites have their own lifecycle. They use FireRed's walking,
  running and facing animations and block the local trainer on occupied
  tiles. The Cable Club allows a shared interaction tile while a trainer queues.
- The bridge requires a live local trainer before joining the world and
  republishes current coordinates on reconnect. Remote sprites expire when
  the local emulator loses its bridge heartbeat.
- FireRed's native cable battles and trades use a separate, versioned
  command mailbox. The leader confirms a match in the Cable Club. Player
  data and commands continue through FireRed's native link handlers.
- Online battles shorten pauses between moves and send consecutive
  commands sooner. Both players still choose their moves and see the
  animations. Single-player battles and trades keep their original timing.
- The bridge and server bound cable queues and terminate stalled or
  rewound sessions. On a link interruption, reconnect and start a new
  Cable Club activity. Use in-game saves to continue across ROM versions.

See [development status](../DEVELOPMENT_STATUS.md) for the scenarios verified
on the current build.

## Battle or trade from the overworld

Walk up to a trainer, face them and press **A**. Choose **Battle**, **Trade**
or **Cancel**. The other trainer can accept or decline. Both players must
be next to each other on the same map. This works in ordinary field maps
including caves. Direct battles use Single Battle rules. Both players
return to the same spot on the same map when they leave the activity.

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

Trainer collision uses local tile occupancy and the latest positions from
the server. Two players can still overlap if they step into the same empty
tile simultaneously. Four-instance overworld play has been tested on one host.
Separate-network play and four-player native battles remain to be verified.

## Windows quick start

See [WINDOWS_QUICK_START.md](../WINDOWS_QUICK_START.md). The multiplayer kit contains an xdelta patch for the matching baseline,
build checksums, and these runtime files:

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

## Two computers over the internet

One player hosts the world server. Each player runs mGBA and a bridge on their
own computer, with both bridges pointing at the host's world server. Leave
both mGBA GDB servers on `127.0.0.1`. The only port that needs to be reachable
from the other computer is the world server's TCP port.

For a Windows host on Tailscale, run `netplay\start-server.bat -Tailscale`
and give players the Tailscale address it prints. See the
[mobile setup](https://github.com/Arda-Duzbeyaz/pokefirered/blob/multiplayer/ios/mobile/README.md#host-the-world-on-windows) for iPhone steps.

For a direct connection, use a DNS name that points to the server and a TLS
certificate valid for that name. The remote player must be able to reach the
server's TCP port through the host firewall and router. Give the other player
the shared join code, stored as a single line in `join-code.txt`. The server's
private key stays on the host.

```sh
python3 netplay/server.py --host 0.0.0.0 --port 8765 \
  --tls-cert fullchain.pem --tls-key privkey.pem --join-code-file join-code.txt
```

On each computer, use the server's DNS name with its certificate. Use a different
identity file for each local emulator instance.

```sh
python3 netplay/gdb_bridge.py --map-file pokefirered_modern.map \
  --world-host play.example.net --world-port 8765 --tls \
  --join-code-file join-code.txt --trainer-name RED --identity-file red.json
```

For a certificate signed by a private CA, pass `--tls-ca ca.pem` to the bridge.
For a private test server, this OpenSSL example generates a certificate with
the server name the clients will use:

```sh
openssl req -x509 -newkey rsa:3072 -nodes -days 30 -subj "/CN=play.example.net" \
  -addext "subjectAltName=DNS:play.example.net" -keyout privkey.pem -out fullchain.pem
```

Share `fullchain.pem` with the players over a trusted channel and replace
`--tls` with `--tls-ca fullchain.pem` in their commands. For a private encrypted network, the host can bind the server to its private
network IP and players can connect to that address using the LAN commands.
On Windows, use `py -3` instead of `python3`.

## Tests

```sh
python3 -m unittest discover -s netplay -v
make -j2 firered_modern
```

For a two-instance test, bring both trainers to the same map, walk into
each other, change maps and reconnect one bridge. At the Cable Club Direct
Corner, choose the same activity on both games. The leader confirms twice.
Use disposable in-game saves for trade testing. After the activity, check
that both players can return to the overworld and start a second session.
