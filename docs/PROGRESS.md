# Progress

What works, how to run it, and known gaps. Updated at the end of every phase.

| Phase | Owner | Status |
|---|---|---|
| 0 Bootstrap and research | everyone | done (tag `p0-bootstrap`) |
| 1 Delta client | Shubham | done (tag `p1-delta-client`); live testnet smoke still to run |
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

## Phase 0: bootstrap and research (done)

- `docs/RESEARCH_LOG.md`: 56 facts checked against primary sources, each with its URL.
- `docs/DELTA_API_NOTES.md`: every item that needed verification is confirmed or corrected.
- `docs/DECISIONS.md`, `docs/ARCHITECTURE.md`, `docs/DEMO_SCRIPT.md`.
- uv project with exact-pinned dependencies, package skeleton, testnet-only configuration (`kavach/config.py`),
  environment check, CI on every push and pull request (merged through PR #1).
- Acceptance: `uv sync`, `uv run pytest -q` (74 passed) and ruff are green locally and in CI. `check_env` runs; it
  reports "ready" once the Delta keys, Telegram and TOTP values are filled into `.env` by hand.

## Phase 1: Delta client (done)

- `kavach/delta/`: testnet-only signer, weight-based rate limiter (429 aware), async REST client with typed errors and
  duplicate-safe order retries, WebSocket client (key-auth, heartbeat, 35 s watchdog, reconnect and resubscribe),
  exact Decimal models with safe rounding (merged through PR #2).
- 84 unit tests; signatures checked against digests computed independently with openssl.
- Live check (needs a testnet Trading key in `.env` and a whitelisted Indian IP):
  `uv run python -m kavach.tools.delta_smoke` places one post-only 1-contract buy 30% below mark, reads it back over
  REST and the `orders` channel, cancels it and prints the latencies. Record the latencies here after the first run.

## How to run

- Install: `uv sync`
- Unit tests: `uv run pytest -q` (testnet tests: `uv run pytest -m testnet`, needs `.env` and a whitelisted Indian IP)
- Lint: `uv run ruff check . && uv run ruff format --check .`
- Environment check: `uv run python -m kavach.tools.check_env` (prints status only, never a value)

## Known gaps

- Toto 2 CPU latency is not published; Phase 5 measures it (EWMA is the fallback).
- The heartbeat `default_ttl` field appears in one docs example only; check it on testnet in Phase 6.
- The REST ticker's mark-IV field is not named in the docs (the WebSocket `ticker` has `qiv`); check a live testnet
  option ticker in Phase 1 or 3.
