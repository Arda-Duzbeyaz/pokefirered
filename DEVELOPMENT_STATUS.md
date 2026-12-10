# Development status — FireRed multiplayer

Updated: 10 December 2026

Primary development branch: `multiplayer/unified-development`.
This branch consolidates `multiplayer/phase-2-link-sessions` (8a54579c)
and `multiplayer/online-foundation` (4ef8184e); both original branches
are retained. The common history contains the GDB resume/diagnostic fixes.

## Current branch milestones

- `0afef590` separated overworld trainer sprites from native link-player
  slots and fixed the Cable Club command queue. In a two-core comparison,
  the baseline showed a send queue overflow during player-data exchange.
  The updated branch waited for leader confirmation, exchanged both player
  blocks and trainer cards, and entered the native two-player Colosseum.
- Both mGBA 0.10.5 cores displayed both trainers, and the moving trainer
  stopped next to the occupied tile. Bridge-first and server-last startup
  worked. Map changes hid both trainers, then restored them on return.
  Stopping an emulator removed its avatar, and restarting it recovered the
  same identity with one avatar. A running trainer selected the running step
  on the other core, and a change of facing propagated.
- A local native single battle exchanged move choices and attacks. The two
  games recorded complementary win and loss outcomes.
- The native Trade Center showed both rosters, accepted both players'
  choices, reconnected the same pair for the trade animation, and put the
  incoming Pokémon in each party. A longer check covers the subsequent
  save and restart. The emulator fixtures started Cable Club matchmaking
  at the native step after the save prompt and triggered the trade seats.
- Cable Club releases and reopens the cable at several points. The server
  now preserves the previous participants and slots for the next battle or
  trade phase. The ROM recognises the post-confirmation trade link type
  `0x1144`. The four-player battle continuation has a host regression test.
- The cross-compiled ROM contains presence mailbox v4 and cable mailbox v5.
  The mailboxes remain 64 bytes at `0x020397E8` and 1320 bytes at
  `0x02039828` respectively. The host suite covers 47 scenarios, including
  frame ordering, stalls, reconnect, save-state cursor rewind and verified TLS.
- Test kits include an xdelta patch and SHA-256 hashes for the exact
  baseline and generated ROM.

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

## Outstanding verification

- Verify the full receptionist and save-prompt path and the post-trade
  return and save reload with disposable in-game saves.
- Repeat battles after returning to the overworld and verify double and
  four-player multi battles with independent mGBA instances.
- Exercise the Windows launchers and two physically separate networks.
  TLS, certificate verification and join codes have passed local tests.
- Stress simultaneous movement, disconnections during gameplay and live
  mGBA save-state restores. Transport cursor rollback has a host test.
- The separate invitation broker still records consent only. Cable Club
  provides the current in-game entry point.
