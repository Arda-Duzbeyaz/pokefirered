# FireRed multiplayer integration plan

## Product behaviour

The intended game is a persistent shared world with independent local game
progress:

- Each player runs their own FireRed instance and keeps their own save.
- The server distributes online trainer presence and current map position.
- Players can play alone when friends are offline; multiplayer is an optional
  layer and must never gate normal story progression.
- Gym, building, cave, and other interiors are independent map instances from
  each player's save. A player entering or completing an interior must not
  lock another player out. Avatars are visible only when both players occupy
  the same FireRed map group/map number.
- Battles and trades are explicit sessions that players initiate and accept;
  they must not interrupt story progress without consent.

The server is not intended to run the whole cartridge in lockstep. It owns
presence and later coordinates negotiated multiplayer sessions. Each game
continues to own its local story flags, party, inventory, and save.

## Current architecture

### Overworld presence

- `netplay/server.py`: four-player TCP presence server with SQLite-backed
  trainer identity and last-known map/position.
- `src/netplay.c` and `include/netplay.h`: fixed 64-byte EWRAM mailbox.
- `src/overworld.c`: publishes local map/tile/facing/gender and draws up to
  three remote linked-trainer avatars.
- `netplay/gdb_bridge.py`: temporary desktop adapter that reads/writes the
  mailbox through mGBA's local GDB Remote Serial Protocol server.
- The game checks map group and map number before showing a remote trainer.
  That makes separate interiors independent: being in a gym in one save does
  not require another save to be in that gym.

### Offline and reconnect behaviour

- The ROM itself remains playable without a running multiplayer server.
- The server marks a disconnected trainer offline but retains the trainer ID,
  resume-token hash, and last-known map/position in SQLite.
- The bridge retains the resume token locally and reconnects using the same
  identity. The last-known position is not treated as a live player until the
  client reconnects.
- Every friend has an independent save file; the server never copies or
  synchronizes story flags or Pokémon.

## Current validation

- 22 host-side Python tests pass.
- The GitHub Actions workflow built the modern ROM and verified that
  `gNetplayMailbox` is in EWRAM.
- The user confirmed that the ROM boots and runs in mGBA without crashing.
- A live multi-instance emulator test has not yet been completed. The first
  runtime gate is to see two real trainer avatars on the same map and verify
  movement and reconnect behaviour.

## Remaining engineering milestones

### 1. Finish the overworld runtime test

Test two, then three, and finally four separate mGBA instances. Verify:
- initial join and avatar appearance;
- movement, facing, and animation;
- map transitions and different interior maps;
- one player continuing while the other is offline;
- disconnect, server restart, and resume;
- local saves remain independent.

Fix any mailbox, sprite-slot, timing, or GDB bridge issues discovered.

### 2. Remote connectivity and security

The current TCP protocol is a localhost/trusted-LAN prototype. Before
public-internet use, add:
- encrypted transport (TLS or an authenticated private-network deployment);
- authenticated account/session creation and token rotation/revocation;
- server-side validation, rate limits, and abuse controls;
- connection recovery and clear world/session ownership;
- a deployment and update process.

Do not expose the current raw TCP server or mGBA GDB port directly to the
public internet.

### 3. Player battles

Use the existing FireRed link-battle state machine rather than inventing a
separate battle rules engine. The missing engineering work is a network
transport adapter for the link communication expected by the ROM, plus a
session broker that handles challenge, accept/decline, battle start, timeout,
disconnect, and return-to-overworld. The session must exchange the required
battle/link data safely and preserve each player's local save. Do not start a
battle until both players accept.

### 4. Pokémon trading

Reuse FireRed's native trade validation and confirmation flow, with a separate
trade invitation/session. The protocol must make the exchange atomic: either
both sides confirm and receive the exchanged Pokémon, or neither side's save
is changed. Disconnect recovery and duplicate-message protection are required.

### 5. Standalone Windows application

Embed the mGBA core and use an in-process memory/link adapter instead of
requiring users to install or configure a visible emulator and GDB server. The
launcher should manage the game, save path, server address, trainer identity,
connection status, and invitations.

## Scope boundaries

The first supported world is four concurrent players because the ROM mailbox
has three remote trainer slots. Expanding the player cap requires
expanding the mailbox/avatar slots and testing object-event capacity.

The current prototype does not implement battles, trading, Pokémon ownership
synchronization, shared story state, shared inventory, server-authoritative
collision, production internet security, or the standalone Windows launcher.
