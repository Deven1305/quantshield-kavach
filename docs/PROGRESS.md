# Progress

What works, how to run it, and known gaps. Updated at the end of every phase.

| Phase | Owner | Status |
|---|---|---|
| 0 Bootstrap and research | everyone | in progress |
| 1 Delta client | Shubham | not started |
| 2 Gateway proxy and Cedar gate | Deven | not started |
| 3 Risk state cache | Deven | not started |
| 4 Lane learning, compiler, owner approval | Akshat | not started |
| 5 Drift watch | Akshat | not started |
| 6 Ladder and actions | Deven | not started |
| 7 Replay venue and scenario 1 | Shubham | not started |
| 8 Agent scenario | Dhruv | not started |
| 9 Marketplace mandate | Dhruv | not started |
| 10 Herd radar | Akshat | not started |
| 11 Alerts and 2FA | Dhruv | not started |
| 12 Dashboard | Dhruv | not started |
| 13 Hardening, metrics, rehearsal | everyone | not started |

## Phase 0: bootstrap and research (in progress)

Done
- `docs/RESEARCH_LOG.md`: 54 facts checked against primary sources, each with its URL.
- `docs/DELTA_API_NOTES.md`: every item that needed verification is confirmed or corrected.
- `docs/DECISIONS.md`, `docs/ARCHITECTURE.md`, `docs/DEMO_SCRIPT.md`.

In review (branch `chore/p0-bootstrap`)
- uv project with pinned dependencies, package skeleton, testnet-only configuration, environment check, CI workflow.

## How to run

Filled in when the bootstrap pull request is merged.

## Known gaps

- Toto 2 CPU latency is not published; Phase 5 measures it (EWMA is the fallback).
- The heartbeat `default_ttl` field appears in one docs example only; check it on testnet in Phase 6.
- The REST ticker's mark-IV field is not named in the docs (the WebSocket `ticker` has `qiv`); check a live testnet
  option ticker in Phase 1 or 3.
