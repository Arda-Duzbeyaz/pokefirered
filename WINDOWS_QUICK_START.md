# FireRed multiplayer — Windows development test

This is a development test using mGBA 0.10.x. It is not yet the finished
standalone Windows application. Each player runs their own FireRed game and
local save; the small server only relays online trainer presence and position.

## What is in the build package

Keep these together after extracting the GitHub Actions artifact:

- `pokefirered_modern.gba` — the modified FireRed ROM.
- `pokefirered_modern.map` — linker map used by the bridge to find the ROM mailbox.
- `netplay/` — Python server, mGBA bridge, and Windows PowerShell helpers.

Install Python 3.10 or newer and mGBA 0.10.x. The server and bridge use only
Python's standard library; no `pip install` is required.

## First test: one PC, two game instances

1. Extract the build artifact to a normal folder, for example
   `C:\\FireRedMultiplayer`. Do not separate the ROM, map, and `netplay` folder.
2. Start mGBA and load `pokefirered_modern.gba`.
3. In mGBA, open **Tools → GDB** (the exact menu wording can vary by build),
   keep the bind address at `127.0.0.1`, set port `2345`, and start the GDB
   server. Do not expose the GDB server to your network.
4. Open PowerShell in `C:\\FireRedMultiplayer` and start the world server:

   ```powershell
   .\\netplay\\start-server.ps1
   ```

5. Open a second PowerShell window in the same folder and start the bridge:

   ```powershell
   .\\netplay\\start-bridge.ps1 -TrainerName ARDA
   ```

6. Wait for the bridge to print that it connected to the world and mGBA GDB
   server. Enter the in-game overworld and walk a few tiles. The bridge reads
   the ROM's EWRAM mailbox and relays the trainer's map and position.

For a second local player, start another mGBA instance with a separate game
save. Enable its GDB server on port `2346`, then run:

```powershell
.\\netplay\\start-bridge.ps1 -TrainerName FRIEND -GdbPort 2346
```

The helper gives each trainer/port a separate identity file. The current ROM
supports three remote trainer slots, so the first world supports up to four
players total (you plus three friends).

## Separate computers on the same trusted LAN

On the host PC, start the server so it listens on the LAN interface:

```powershell
.\\netplay\\start-server.ps1 -HostAddress 0.0.0.0
```

Allow Python through Windows Firewall for **Private networks only**. Find the
host PC's LAN IPv4 address with `ipconfig`. On each friend's PC, run the bridge
with that LAN address, for example:

```powershell
.\\netplay\\start-bridge.ps1 -TrainerName FRIEND -WorldHost 192.168.1.25
```

Each friend still runs their own mGBA instance and starts its GDB server on
`127.0.0.1:2345` locally. The GDB port must never be forwarded or exposed to
the LAN.

**Security:** the current world-server protocol is an unauthenticated,
unencrypted development protocol. Use it only on localhost or a trusted LAN.
Do not port-forward TCP 8765 or expose it directly to the public internet.
For remote friends outside your LAN, we must first add secure transport and
account/session hardening (or use a private encrypted network as an interim
step).

## How offline play and separate interiors work

- You can open the ROM and play normally while the server or your friends are
  offline. The game and save are local; multiplayer is an optional overlay.
- Each player has their own save, story flags, badges, party, and inventory.
- Remote trainer sprites are displayed only when both players are on the same
  FireRed map. If one player enters a gym or building while another remains
  outside, they are on different maps and do not block one another. They can
  enter and finish the gym independently.
- The current prototype does not synchronize battles, trades, Pokémon, items,
  story progress, or collisions.

## Reconnecting

Keep the identity JSON created under `%LOCALAPPDATA%\\FireRedNetplay`. The bridge
reuses it to resume the same trainer after a disconnect or server restart. Do
not delete the file if you want to keep that trainer identity.

## Troubleshooting

- **Bridge cannot find the map:** keep `pokefirered_modern.map` beside the
  `netplay` folder, or pass `-MapFile "C:\\path\\to\\pokefirered_modern.map"`.
- **Cannot connect to GDB:** make sure mGBA's GDB server is running on the same
  port passed to `-GdbPort` and bound to `127.0.0.1`.
- **Cannot connect to world:** start `start-server.ps1` first; check the server
  host/port and Windows Firewall.
- **No remote trainer appears:** both players must be in the overworld on the
  same map, and both bridges must be connected. This is the first live runtime
  test we need to complete.
- **Trainer name rejected:** FireRed trainer names are limited to seven
  characters in this prototype.
