# Multiplayer prototype protocols

## World server protocol v1

All server messages are UTF-8 JSON objects terminated by `\n` over TCP. The
first message is `hello`; the server returns `welcome` with a stable `playerId`,
resume token, and the online-player snapshot.

New trainer:

```json
{"type":"hello","protocol":1,"world":"kanto","trainer":{"name":"ASH","gender":0}}
```

Resume an existing trainer:

```json
{"type":"hello","protocol":1,"world":"kanto","playerId":"...","resumeToken":"...","trainer":{"name":"ASH","gender":0}}
```

Movement update:

```json
{"type":"move","seq":1,"mapGroup":0,"mapNum":1,"x":12,"y":9,"facing":4}
```

`facing` follows FireRed's direction constants: 1=south, 2=north, 3=west,
4=east. The server persists map group, map number, coordinates, facing and
trainer identity. An updated bridge includes `initialState` in `hello`,
using the movement fields without `seq`, so a resumed trainer appears at the
emulator's current location. `flags` is optional on both messages. Only
running and native-link activity are relayed. The live local trainer flag
stays within the emulator mailbox. It does not store Pokémon, inventory or story progress.

## Online roster and battle view

A world accepts 20 connections. Updated clients allow 16 KiB per server
message. Client requests remain limited to 4 KiB. Each public player
includes a seven-byte ASCII tag, a world-unique colour index from 0 to 19
and an optional live battle view.

The server advertises battleViewBytes equal to 28 in welcome. Clients send
battle_view with a data field of 56 lowercase hex characters when the view
changes, and an empty string to clear it. The first four bytes hold active
battler count (2 or 4), turn, outcome and opponent colour plus one. The
server sets the last byte using the linked pair, or zero outside a two-player
link. Four six-byte records follow in battle position order. Each contains
little-endian 16-bit species and last move, then level and HP percentage.
Unused records are zero. Only the game running the simulation sends a view.
The view travels to the current world as player_state, outside the cable
queues. A spectator cannot issue battle commands through this channel.
Battle views are complete snapshots. The server skips a spectator update
when that socket already has 64 KiB queued. The next view or world snapshot
restores the current state. Closing a battle link clears its public feed.

### Roster extension v1

Check the signature, version and size before writing to gNetplayRoster.
The original remote sequence covers the first three players and all
bridge-owned roster bytes in the same transaction.

| Offset | Bytes | Contents |
|---:|---:|---|
| 0 | 8 | Magic 0x54534F52, version 1, size 420 |
| 8 | 4 | Total online including self and three padding bytes |
| 12 | 192 | 16 additional remote player records |
| 204 | 152 | 19 name and colour records. Bit 7 of colour indicates a live fight |
| 356 | 32 | Selected trainer hash and confirmed remote view |
| 388 | 4 | Trainer hash requested by the game |
| 392 | 28 | Local battle view published by the game |

## ROM/desktop mailbox v4

The GBA ROM and desktop bridge share a 64-byte little-endian structure in
EWRAM. The linker map exports the symbol `gNetplayMailbox`; the bridge resolves
its address from the map file. The mailbox layout is:

| Offset | Size | Field |
|---:|---:|---|
| 0 | 4 | Magic `0x4B4E544F` |
| 4 | 2 | Version (`4`) |
| 6 | 2 | Structure size (`64`) |
| 8 | 4 | Local sequence counter |
| 12 | 4 | Remote sequence counter |
| 16 | 12 | Local trainer state |
| 28 | 12 | Remote trainer slot 0 |
| 40 | 12 | Remote trainer slot 1 |
| 52 | 12 | Remote trainer slot 2 |

Each 12-byte trainer state is:

| Relative offset | Size | Field |
|---:|---:|---|
| 0 | 1 | Active flag |
| 1 | 1 | Gender (0 or 1) |
| 2 | 1 | Facing (1–4) |
| 3 | 1 | Map group |
| 4 | 1 | Map number |
| 5 | 1 | X tile |
| 6 | 1 | Y tile |
| 7 | 1 | Flags. Bit 0 marks a live local trainer, bit 1 marks running, and bit 2 marks a trainer using native link. |
| 8 | 4 | Player ID hash |

The ROM publishes local state with an odd/even sequence counter: odd while a
record is being written, then even when complete. The bridge reads the record
and checks the sequence again before sending it to the server.

The bridge publishes the three remote states with the same seqlock convention:
write an odd remote sequence, write all three 12-byte records, then publish the next
even sequence. The ROM only consumes a snapshot if the sequence is even and
unchanged across the read.

## Desktop memory transport

For this development milestone, `gdb_bridge.py` uses mGBA's GDB Remote Serial
Protocol against a GDB server bound to `127.0.0.1`. It only issues `m` (read
memory) and `M` (write memory) commands to the EWRAM mailbox. The final Windows
application is intended to embed the mGBA core and use its in-process bus API
instead of exposing a GDB port.

## Battle invitation negotiation (server-side foundation)

The world server supports explicit, expiring battle invitations. These messages
only negotiate consent; they do not yet bind an invitation to the separate native Cable Club
transport or start a battle in the ROM.

Challenge:

```json
{"type":"battle_challenge","targetPlayerId":"<online-player-id>"}
```

The challenger receives `battle_challenge_sent`; the target receives
`battle_invite` with a `battleId`, challenger summary, and 30-second expiry.

Accept or decline (only the invited target may respond):

```json
{"type":"battle_response","battleId":"<battle-id>","accept":true}
```

A declined invitation produces `battle_declined` for the challenger and
`battle_response_ack` for the target. An accepted invitation produces
`battle_negotiated` for both participants. The current response explicitly
marks the battle transport as `not_yet_attached`: this is an invitation/session
broker milestone, not a playable battle yet. The challenger may cancel a
pending invitation with `battle_cancel`. Pending invitations are cancelled
when either participant disconnects. A trainer can participate in only one
pending invitation at a time. Expired invitations are cleared on heartbeat or
new challenges; completed invitations are not retained.

The next invitation milestone is to bind the accepted invitation to the
existing experimental Cable Club transport and ROM interaction UI. The ROM must
not enter battle until the native link handshake is implemented and both
players have accepted.

## Native Cable Club link transport (experimental)

The separate ROM link mailbox `gNetplayLinkMailbox` uses magic
`0x4B4C4E54`, version 6 and a size of 1320 bytes. The header is 40 bytes,
followed by 16 transmit packets of eight little-endian u16 words and 16
receive packets of four players' eight-word commands. Each ring uses
separate producer/consumer counters. A session generation counter changes
when the ROM opens a new link activity. Both mailbox symbols must be
resolved from the same ROM build's linker map.

A bridge sends `link_join` with an integer `linkType` and a per-connection
`requestId` echoed in `link_waiting` and `link_ready`. The server matches
players from the same world and link type, sends `link_waiting` until the
required count is met, and sends `link_ready` with sessionId, playerSlot,
playerCount and players. Supported types include 0x1111, 0x1122, 0x1133 and 0x1144 for trade, 0x2233 and 0x2244
for two-player battles, and 0x2255 for four-player multi battle. The 0x2211
battle execution phase and trade continuation phases preserve their original
group and slots. A multi battle carries all four players into that phase. Each participant sends `link_frame` with sessionId, seq (starting
at 1) and eight unsigned 16-bit words; the server acknowledges and relays
complete frames in player-slot order. Frames must be consecutive. The bridge
keeps at most 16 unassembled outgoing frames in flight per player. The ROM
retains unsent commands while the bridge catches up and may skip idle
transfers. Both queues keep producer and consumer cursors separate. The bridge
aborts a session if a save-state rewinds its mailbox cursors.

In active online battles the ROM skips new all-zero transfers when at
least two frames are still waiting for the bridge. It assigns no sequence
number to these skipped idles. Non-empty commands retain the full ring
capacity, retry on backpressure and keep their original order. The desktop
bridge polls at 10 ms in the battle phase and 20 ms in the field by default.
An explicit `--poll-interval` in seconds overrides both.

If a required partner has disconnected or a continuation waits more than
15 seconds to assemble its original group, the server sends
`link_join_failed` with the current `requestId` and a reason. The bridge
signals a link failure to the ROM and keeps its presence connection. Initial
Cable Club matchmaking continues to follow the native lobby's wait and cancel
behavior.

For timed Cable Club matchmaking, the game shows the matched player count
before the leader confirms. The leader sends FireRed's native link-type
command to begin player-data exchange. The receiving games stay on the
lobby screen until that command arrives.

A leave, disconnect, sequence error, or eight seconds without an assembled
frame ends the cable session. During the `0x1144` trade save, the ROM sets
game flag bit 1 while writing flash. The bridge sends `link_saving` with the
active `sessionId` and a boolean `saving`. Each participant can request one
90-second window. Frame order, disconnect handling and presence heartbeats
continue during the save window. Peers receive `link_end`. The bridge delivers
queued commands before signalling the end, including native close commands
already queued by the server. This leaves the overworld session available.

## Overworld invitations

The ROM and bridge share a 40-byte `gNetplayDirectMailbox` with magic
`0x444C4E54`. It carries menu commands, invitation events and a token for
the first native link session. The bridge resolves this symbol from the
linker map. The ROM publishes its command sequence after writing the command
and argument.

The bridge sends `direct_invite` with a target player ID and an activity
(`battle` or `trade`). The server requires adjacent trainers on the same
map in the same world. Only the invited trainer can accept via
`direct_reply`. Both bridges receive `direct_ready` upon acceptance and
include the token in their first `link_join`. The server pairs the invited
trainers in their own queue. Native Cable Club handoff rules apply after
that first phase. Leaving the map, moving out of range, cancellation,
disconnect or expiry closes a pending invitation.
