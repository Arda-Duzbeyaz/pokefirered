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
trainer identity. It does not store Pokémon, inventory or story progress.

## ROM/desktop mailbox v2

The GBA ROM and desktop bridge share a 64-byte little-endian structure in
EWRAM. The linker map exports the symbol `gNetplayMailbox`; the bridge resolves
its address from the map file. The mailbox layout is:

| Offset | Size | Field |
|---:|---:|---|
| 0 | 4 | Magic `0x4B4E544F` |
| 4 | 2 | Version (`2`) |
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
| 7 | 1 | Reserved |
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
only negotiate consent; they do not yet connect FireRed's native link-battle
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
pending invitation at a time.

The next battle milestone is to connect this negotiated session to FireRed's
native link-battle state machine through a transport adapter, with battle
payload framing, sequencing, timeout, and disconnect recovery. The ROM must
not enter battle until the native link handshake is implemented and both
players have accepted.
