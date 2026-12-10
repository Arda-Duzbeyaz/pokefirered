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

## ROM/desktop mailbox v1

The GBA ROM and desktop bridge share a 64-byte little-endian structure in
EWRAM. The linker map exports the symbol `gNetplayMailbox`; the bridge resolves
its address from the map file. The mailbox layout is:

| Offset | Size | Field |
|---:|---:|---|
| 0 | 4 | Magic `0x4B4E544F` |
| 4 | 2 | Version (`1`) |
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
