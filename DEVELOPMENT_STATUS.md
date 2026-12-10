# Development status — FireRed multiplayer

Updated: 10 December 2026

Primary development branch: `multiplayer/unified-development`.
This branch consolidates `multiplayer/phase-2-link-sessions` (8a54579c)
and `multiplayer/online-foundation` (4ef8184e); both original branches
are retained. The common history contains the GDB resume/diagnostic fixes.

## Current branch milestone

- The ARM build passes with presence mailbox v4 and cable mailbox v5. Their
  sizes and addresses remain 64 bytes at `0x020397E8` and 1320 bytes at
  `0x02039828`.
- Two headless mGBA 0.10.5 cores with separate saves, real GDB bridges and a
  TLS world server rendered both trainers. Walking into the stationary
  trainer stopped on the adjacent tile. The original build allowed the
  moving trainer through the same occupied tile.
- Under the same two-core setup, the original cable adapter reported
  a send queue overflow during player-data exchange. The updated adapter
  waits for leader confirmation, forwards both player-data blocks and
  trainer cards, and applies backpressure without dropping native commands.
  Both cores entered the native two-player Colosseum after the exchange.
- The host suite exercises concurrent cable frames, sequence gaps, stalled
  games, initial trainer positions, reconnect, and authenticated TLS.
- Build packages include a verified delta against the exact baseline ROM
  build. The checksums identify both required input and expected output.
- The two-core harness started Cable Club matchmaking at the native script
  step after the save prompt. Full receptionist-to-results play, trading,
  and a test across separate internet connections are pending.

## Verified baseline

- The owner confirmed two independent mGBA instances connect to the same
  local server and both trainers appear; the GDB attach freeze was resolved
  and all four diagnostic read probes passed.
- The presence mailbox (64 bytes, version 2), three remote slots, map-based
  visibility, movement and separate local saves remain the design.
- The Python server has SQLite identities, resume tokens and heartbeat cleanup.
- The phase-two branch compiled successfully with a second native link
  mailbox (1320 bytes, version 3) and Cable Club matchmaking/frame relay.
  Prior phase-two successful build: https://github.com/Arda-Duzbeyaz/pokefirered/actions/runs/48475417093
- The foundation branch contains server-side challenge/accept/decline
  negotiation, tested in its prior successful build:
  https://github.com/Arda-Duzbeyaz/pokefirered/actions/runs/48477932240

## Consolidated build — CI verified

- Retains the phase-two native link adapter, bridge, Cable Club tests and
  both EWRAM mailboxes, and adds the foundation invitation handlers/tests.
- Expired invitations are cleaned up on heartbeats/new challenges; terminal
  invitation records are released. New invitations reject players already
  in Cable Club matchmaking or an active link session.
- Invitation consent is still separate from native link matchmaking; no
  direct overworld invitation UI or automatic handoff is implemented.
- Build artifact includes diagnostic launchers and test instructions.
- Unified build commit `1ff5b8a8d6a5cf44445bda85cd1f8dc6cf904699` passed CI on
  10 December 2026: all 37 host tests passed, the ARM FireRed ROM compiled,
  and both EWRAM mailboxes were verified without overlap. Presence mailbox:
  `0x020397E8` (64 bytes); native link mailbox: `0x02039828` (1320 bytes).
- Successful build and download: https://github.com/Arda-Duzbeyaz/pokefirered/actions/runs/48578191324
  Artifact `pokefirered-modern-gba`, ID `16420733960`, expires 24 December 2026.
  Use the ROM, map and bridge from the same package; keep the previous
  working setup intact. Live gameplay remains unverified on this build.

## Latest overworld interaction fixes

- The Cable Club queue can freeze the first local player while it waits. Online
  trainer avatars are now excluded from collision checks for the local player,
  allowing the second player to use the same single receptionist interaction
  tile without making online trainers invisible or globally non-collidable.
- FireRed's native link teardown clears `gLinkPlayerObjectEvents` without
  deactivating the associated object events. Netplay now tracks its object-event
  IDs separately and explicitly destroys the remote sprite/object before the
  native link slots are cleared. The link-state callback also refreshes online
  presence while the overworld is active and no native link partners are
  connected, so a remote avatar can respawn after a cancelled matchmaking wait.
- A follow-up audit found that the EWRAM linker segment is `NOLOAD` and the
  startup code clears it. The static non-zero initializer for
  `sNetplayTrainerObjectEventIds` therefore was not applied at runtime:
  its zero value could be mistaken for object event 0 (the local trainer).
  Removal now requires an active matching remote link slot and explicitly
  protects the local player's object-event ID. A runtime-initialised flag also
  prevents native link cleanup from treating the zero-filled EWRAM table as
  valid before netplay has initialised. Tracking is initialised and stale
  remote avatars are safely cleaned by `Netplay_Init`.
- This is a source-level root-cause fix; the new ROM build and standalone
  plus two-instance gameplay regression checks are pending.

## Startup and native-link hardening in progress

- Added a bridge heartbeat bit without changing either EWRAM mailbox layout.
  The ROM now requires a fresh heartbeat transition, a ready local trainer
  sprite and a short map warm-up before showing remote avatars; stale remote
  avatars are removed when the bridge is absent or stops polling. The bridge
  also requires a ROM-published READY bit before it can advertise a trainer,
  so a stale active mailbox from a save-state cannot start the server session
  before the current local sprite has been recreated.
- Bumped the presence mailbox protocol to version 3 and the link mailbox to
  version 4. Old emulator save-states now trigger a clean netplay reset, while
  an old desktop bridge cannot accidentally join using the previous heartbeat
  protocol. EWRAM structure sizes and addresses remain unchanged.
- Remote trainer object events now carry a dedicated local-ID marker, allowing
  cleanup even if FireRed has already cleared the native link-player slot array.
  Legacy linked-trainer sprites are also cleaned safely when no native link
  session owns those slots.
- Added an explicit native-link-open check so the overworld netplay updater
  pauses as soon as FireRed opens a cable session, rather than waiting until
  `gFieldLinkPlayerCount` becomes nonzero.
- The desktop bridge now reports sent/received Cable Club frame counts, separates
  idle frames intentionally skipped by the ROM adapter, and reports native
  command counts per player slot (`LINK_TYPE`, `BLOCK_INIT`, `BLOCK_CONT`, etc.).
  This will identify whether the battle freeze occurs before the FireRed player
  data exchange, during its block transfer, or after command delivery.
- These are source-level fixes. The new ROM build and two-instance regression
  tests are still required; live battles and trades remain unverified.

## Next gates

1. Run unified CI and compile the updated ROM.
2. Verify the second player can reach and use the Cable Club receptionist
   while the first player is waiting.
3. Cancel matchmaking and verify both remote trainers remain visible and
   no invisible collision obstacles remain.
4. Repeat join/cancel several times, including map changes and reconnects.
5. Complete a native Cable Club single battle, then test trading on disposable
   saves and verify return-to-overworld behaviour.
6. Integrate direct overworld invitations, secure internet deployment,
   cooperative/social features and the standalone Windows client.

Each player's original game, party, inventory, story and save remain
independent. Public internet security, finished battles/trades, standalone
Windows application and cooperative story gameplay are not complete.

## Transport review notes

Before shipping beyond local development, add regression coverage for missing
link-frame sequences, queue saturation, frame ordering and link-session
progress timeouts. Code inspection identified potential command loss on ROM
queue overflow; these are review findings, not confirmed live failures.
Collect the first two-player Cable Club trace before changing native timing
assumptions. Do not test trades with irreplaceable saves.
