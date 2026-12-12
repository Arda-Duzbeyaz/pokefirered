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
