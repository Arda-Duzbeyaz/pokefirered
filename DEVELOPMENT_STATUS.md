# Development status — FireRed multiplayer

Updated: 10 December 2026

Primary development branch: `multiplayer/unified-development`.
This branch consolidates `multiplayer/phase-2-link-sessions` (8a54579c)
and `multiplayer/online-foundation` (4ef8184e); both original branches
are retained. The common history contains the GDB resume/diagnostic fixes.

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
  native link slots are cleared. This addresses invisible collision ghosts
  after cancelling a Cable Club activity.
- These are source-level fixes; unified ROM build and two-instance gameplay
  regression checks are pending.

## Next gates

1. Build and test the Cable Club waiting/second-player interaction.
2. Cancel the queue and verify both remote trainers reappear without invisible
   collision obstacles.
3. Repeat join/cancel several times and check map changes/reconnects.
2. With backup copies of distinct saves, test two-player movement, map
   transitions, disconnect/reconnect, then a native Cable Club single battle.
3. Test native trading using disposable saves, including interruptions and
   returning to the overworld; do not claim atomic trade safety yet.
4. Fix observed ROM-side timing/transport issues; test four-player multi-battle.
5. Integrate explicit invitations with native session matching and a game UI.
6. Add authenticated encrypted internet connectivity and deployment; keep
   GDB strictly on loopback and the current world server off public networks.
7. Expand cooperative/social gameplay and build an embedded Windows client.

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
