# FireRed Link for iPhone

## 12 December 2026

* GitHub cancelled the first four iOS jobs before allocating macOS hosts.
  [Run 3](https://github.com/Arda-Duzbeyaz/pokefirered/actions/runs/48877393051)
  reports a hosted runner capacity issue. Default to the Intel macOS 15 pool
  and keep the iPhone device target. The Delta scheme uses model sources
  already in Git. Only the standalone regeneration scheme needs mogenerator.
* Verified both patches against the pinned checkouts, checked the workflow,
  and ran the host bridge tests. Device signing and live play are separate checks.
