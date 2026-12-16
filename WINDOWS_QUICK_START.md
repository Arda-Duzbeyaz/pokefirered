# FireRed multiplayer — Windows development test

This is a development test using mGBA 0.10.x. It is not yet the finished
standalone Windows application. Each player runs their own FireRed game and
local save. The server relays trainer positions and native Cable Club traffic.

## Prepare the game and bridge

Extract the `firered-multiplayer-kit` artifact into a normal folder. It includes
the Python server and bridge, Windows launchers, a linker map, and a patch.

1. Use an existing multiplayer baseline build from commit
   `841dfaf2fed5d76c992b148b695dd350b2cd6e08`. Rename your copy `baseline.gba`.
   In PowerShell, compare `Get-FileHash -Algorithm SHA256 baseline.gba` with
   the baseline entry in `rom-checksums.txt`.
2. With xdelta3 installed, run
   `xdelta3 -d -s baseline.gba firered-multiplayer.xdelta pokefirered_modern.gba`.
   Compare the resulting game's hash with the second entry in the checksum
   file.
3. If your baseline hash differs, build the current branch instead. Follow the
   [toolchain setup](INSTALL.md), run `make -j2 firered_modern`, then use the
   `.gba` and `.map` from that build together with `netplay/`.

Install Python 3.10 or newer and mGBA 0.10.x. The Python scripts use the
standard library.

## First test: one PC, two game instances

1. Extract the build artifact to a normal folder, for example
   `C:\\FireRedMultiplayer`. Do not separate the ROM, map, and `netplay` folder.
2. Start mGBA and load `pokefirered_modern.gba`.
3. In mGBA, open **Tools → GDB** (the exact menu wording can vary by build),
   keep the bind address at `127.0.0.1`, set port `2345`, and start the GDB
   server. Do not expose the GDB server to your network.
4. Double-click `netplay\\start-server.bat`. Leave its black server window open.

5. Double-click `netplay\\start-bridge.bat`. Enter your trainer name (for example
   `ARDA`), GDB port `2345`, world host `127.0.0.1`, and gender (`0` male,
   `1` female). Leave this window open too.

6. Wait for the bridge to print that it connected to the world and mGBA GDB
   server. Enter the in-game overworld and walk a few tiles. The bridge reads
   the ROM's EWRAM mailbox and relays the trainer's map and position.

For a second local player on the same PC:

1. Make a folder such as `C:\\FireRedMultiplayer\\Player2` and copy the exact
   same `pokefirered_modern.gba` into it. Keep the shared `.map` and `netplay`
   folder in the main `C:\\FireRedMultiplayer` folder.
2. Start a **separate mGBA process/window** and load the copy from `Player2`.
   Keep each instance's save file separate (the easiest setup is mGBA's
   default save-beside-ROM setting, which creates a different `.sav` beside
   each ROM copy). Do not point both instances at the same save file.
3. In the second mGBA instance, start its GDB server bound to `127.0.0.1` on
   port `2346`.
4. Double-click `netplay\\start-bridge.bat` again. Enter `FRIEND`, GDB port
   `2346`, world host `127.0.0.1`, and the avatar gender.

Use two independent mGBA processes, not **File → New multiplayer window**:
that menu connects the emulators with a local link cable, whereas this first
test needs two independent game sessions connected only through the presence
server.

The helper gives each trainer and port a separate identity file. Up to 20
people can join a world. Update the ROM, bridges and server together.
Back up each player's in-game save before updating. Use Continue instead
of loading a save state from the old version.

### Names, outfits and live battles

The top-left counter stays visible when watching a battle. It includes you
and trainers on other maps. Names come from the
multiplayer connection settings. Each connected trainer gets a unique
cap and jacket combination.

Open **START → WATCH** from the normal field menu. Use **Left** and
**Right** to switch live fights and **B** to return. WATCH takes the
EXIT row while online. B and START still close the menu. The view shows
active battlers, HP percentages, levels, turn and last moves in singles.
It works across maps and uses no Cable Club slots. Anyone in this world
can see this information while a player battles.

Online battles automatically shorten the gaps between moves. Both players
should use the updated build. You still have the full time to pick a move.
Leave the emulator at normal speed so both games can keep up.

On a Windows Tailscale host, run **netplay\start-server.bat -Tailscale**
and share the address it prints with the players. Keep the original
kanto-world.sqlite3 file when updating the server to retain identities.

## Test native Cable Club battles and trades

You can also start a Single Battle or trade on the same map, including
inside a cave. Face an adjacent online trainer and press **A**, then choose
**Battle** or **Trade**. The other trainer accepts or declines in their
game. Use the matching ROM, map, bridge and server from the current kit.

This unified development build includes an experimental transport for FireRed's existing
Cable Club link protocol. It does not replace the original battle or trade
rules.

Before testing, close both emulators and back up each separate .sav file.
Use disposable copies for trade testing, never your only save. Keep the old
working package in a separate folder. Use matching ROM, map, server and
bridge files from this build; do not mix versions.

1. Keep the single world-server window running.
2. Keep both mGBA instances and both bridge windows running.
3. In each game, go upstairs in a Pokémon Center and enter the Cable Club.
4. For the first test, have both players choose the same **Single Battle**
   option. Do not start a four-player Multi Battle yet.
5. Watch both bridge windows. A successful match prints
   `Cable Club session ready: slot 1/2` on one player and `slot 2/2` on the
   other.
6. Complete the normal in-game link handshake and check whether the battle
   starts and finishes correctly.
7. After that test, repeat with both players choosing **Trade**.

If a bridge says it is waiting, check that both players selected the same
Cable Club activity. If one player disconnects during a battle or trade,
reconnect to the world and enter the Cable Club again. The overworld
connection can resume independently.

If a battle or trade hangs or shows a link error, capture both bridge logs
and game screens. For a playtest across different networks, use the TLS or
private-network configuration below.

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

The basic LAN commands use plain TCP. For friends on a different network,
follow the [TLS or private-network setup](netplay/README.md#two-computers-over-the-internet).

## How offline play and separate interiors work

- You can open the ROM and play normally while the server or your friends are
  offline. The game and save are local; multiplayer is an optional overlay.
- Each player has their own save, story flags, badges, party, and inventory.
- Remote trainer sprites are displayed only when both players are on the same
  FireRed map. If one player enters a gym or building while another remains
  outside, they are on different maps and do not block one another. They can
  enter and finish the gym independently.
- Trainers on the same map block one another on occupied tiles. During
  Cable Club matchmaking, players can share the receptionist's tile.
- See the [development status](DEVELOPMENT_STATUS.md) for the battle and
  trade flows exercised in mGBA.

## Reconnecting

Keep the identity JSON created under `%LOCALAPPDATA%\\FireRedNetplay`. The bridge
reuses it to resume the same trainer after a disconnect or server restart. Do
not delete the file if you want to keep that trainer identity.

## Troubleshooting

- **Bridge cannot find the map:** keep `pokefirered_modern.map` beside the
  `netplay` folder, or pass `-MapFile "C:\\path\\to\\pokefirered_modern.map"`.
- **Cannot connect to GDB:** make sure mGBA's GDB server is running on the same
  port passed to `-GdbPort` and bound to `127.0.0.1`.
- **Cannot connect to world:** check that the server is running and that
  both bridges use the correct host, port and TLS settings.
- **No remote trainer appears:** both players must be in the overworld on the
  same map and both bridges must be connected. Allow a moment for map loading
  and the first position update.
- **Trainer name rejected:** FireRed trainer names are limited to seven
  characters in this prototype.
