# FireRed Link for iPhone

## 12 December 2026

* GitHub cancelled the first four iOS jobs before allocating macOS hosts.
  [Run 3](https://github.com/Arda-Duzbeyaz/pokefirered/actions/runs/48877393051)
  reports a hosted runner capacity issue. Default to the Intel macOS 15 pool
  and keep the iPhone device target. The Delta scheme uses model sources
  already in Git. Only the standalone regeneration scheme needs mogenerator.
* Verified both patches against the pinned checkouts, checked the workflow,
  and ran the host bridge tests. Device signing and live play are separate checks.

* `1e8e3f1` obtained an Intel runner and completed source preparation. Xcode
  26.3 rejected legacy VBA-M `register` declarations with project-wide C++17.
  Compile the bridge separately with C++17 and preserve VBA-M's own dialect.
* Added a Tailscale port check, world count, connection feedback and pause
  servicing. A short foreground pause keeps the world socket, while background,
  state restoration and stopping a game clear the live session. No UI code
  writes to emulator memory.
* 55 Python server/desktop checks, 7 bridge tests and 7 mixed-core checks
  passed on Linux. The last set runs an original ARM test program on pinned
  VBA-M and mGBA, using both emulators' real work RAM with synthetic link data.
  That checks transport and memory access only. It cannot verify iOS UI,
  physical networking or complete battles and trades in FireRed.

* `2965256` passed all 69 Linux checks in [Actions](https://github.com/Arda-Duzbeyaz/pokefirered/actions/runs/49015945706).
  `fa5d69a` added a simulator-only host that links the actual Delta GBA
  framework and SwiftUI menu. Its original 4 KiB test program stays out of
  the device application.
* Delta 2.0.2 uses new SDK types in its display, pause and purchase code,
  including the iOS 27.2 purchase token API. Select Xcode 27.2 on the
  dedicated runner for the device build. Keep the simulator harness on
  Intel because it builds only the GBA framework and multiplayer view.
* Rebuilt Android's original bridge from `abb7702` independently. Five
  additional Linux checks passed, including Android inviting iOS, 256
  synthetic lobby frames and 256 native battle frames in both directions,
  trade handoffs, a desktop client and a 33-second foreground pause without
  changing emulated RAM or losing the player ID. Pin this test in CI.

* `aaeecdf` passed all 74 [crossplay checks](https://github.com/Arda-Duzbeyaz/pokefirered/actions/runs/49017366803/job/150770555273)
  on GitHub. The first Simulator compile exposed Swift's private synthesized
  initializer for the connection view. Add an explicit closure initializer
  for both callers. Include a failure screenshot and process logs if the
  simulator harness fails at runtime.
