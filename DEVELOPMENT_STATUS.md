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

## Consolidated candidate

- Retains the phase-two native link adapter, bridge, Cable Club tests and
  both EWRAM mailboxes, and adds the foundation invitation handlers/tests.
- Expired invitations are cleaned up on heartbeats/new challenges; terminal
  invitation records are released. New invitations reject players already
  in Cable Club matchmaking or an active link session.
- Invitation consent is still separate from native link matchmaking; no
  direct overworld invitation UI or automatic handoff is implemented.
- Build artifact includes diagnostic launchers and test instructions.
- Unified-branch CI and live gameplay validation are required before this
  candidate can replace the known working local setup.

## Next gates

1. Verify unified CI host tests, ROM build and both mailbox checks.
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
