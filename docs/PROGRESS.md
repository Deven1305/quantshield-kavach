# Progress

What works, how to run it, and known gaps. Updated at the end of every phase.

| Phase | Owner | Status |
|---|---|---|
| 0 Bootstrap and research | everyone | done (tag `p0-bootstrap`) |
| 1 Delta client | Shubham | done (tag `p1-delta-client`); live testnet smoke still to run |
| 2 Gateway proxy and Cedar gate | Deven | done (tag `p2-gateway`); testnet acceptance still to run |
| 3 Risk state cache | Deven | done (tag `p3-state`); live testnet session still to run |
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

## Phase 2: gateway proxy and Cedar gate (done)

- `kavach/gateway/`: Cedar schema and policies (one forbid per reason code, tagged `@id`), atomic entity store,
  decision engine (policies parsed once; `NoDecision` or any evaluation error fails safe), order-path service (pace,
  hours, leverage, 50 ms budget, 2FA holds, batch checks, product-field consistency), Delta-compatible routes,
  dashboard routes behind the admin token, SSE, DuckDB decision log, latency metrics (merged through PR #3).
- `kavach/venue/`: testnet venue (single-shot forwarding) and the offline dry-run venue; `kavach/server.py` composes
  everything outside the gateway package; an allowlist test proves the order path imports no model or watcher code.
- Measured (quiet laptop, `uv run pytest -m bench`): Cedar p50 about 210 us, p99 620 to 860 us over 10,000 evaluations.
- Dry-run acceptance (real uvicorn + `kavach.sims.bots.test_bot`): in-lane order accepted; `SIZE_ABOVE_LANE`,
  `SYMBOL_NOT_IN_LANE` and `LEVERAGE_ABOVE_LANE` denied; close-all held for 2FA; cancel accepted.
- Testnet acceptance (needs keys and a whitelisted Indian IP): `KAVACH_VENUE=testnet` server, then the test bot; the
  in-lane order must come back with a real testnet order id.

## Phase 3: risk state cache (done)

- `kavach/state/`: market view (Delta greeks first, Black-76 fallback flagged approximate, all exposure in BTC), risk
  state (positions at mark, realized and unrealized P&L in rupees, IST day rollover, net delta, cancel and error rates,
  staleness), the 6.3 risk-reducing rule, and the Delta WebSocket feed (merged through PR #4).
- The gate now enforces `DELTA_ABOVE_LANE` and `DAY_LOSS_CAP` from real positions and marks; a stale feed or an
  unknown delta (live or replay) fails safe for new risk; the server publishes state and metrics events every second.
- Live check (testnet keys, whitelisted Indian IP): run the server with `KAVACH_VENUE=testnet`, place a 1-contract
  post-only order through the test bot, and watch the `state` events: positions, net delta and day P&L for the key.

## How to run

- Install: `uv sync`
- Unit tests: `uv run pytest -q` (testnet tests: `uv run pytest -m testnet`, needs `.env` and a whitelisted Indian IP)
- Lint: `uv run ruff check . && uv run ruff format --check .`
- Environment check: `uv run python -m kavach.tools.check_env` (prints status only, never a value)
- Server: `uv run uvicorn kavach.server:app --port 8080` (`KAVACH_VENUE=dryrun` to stay offline)
- Test bot against a running server: `uv run python -m kavach.sims.bots.test_bot --base-url http://127.0.0.1:8080`
- Cedar latency benchmark: `uv run pytest -m bench -s` (on a quiet machine)

## Known gaps

- Toto 2 CPU latency is not published; Phase 5 measures it (EWMA is the fallback).
- The heartbeat `default_ttl` field appears in one docs example only; check it on testnet in Phase 6.
- The REST ticker's mark-IV field is not named in the docs (the WebSocket `ticker` has `qiv`); check a live testnet
  option ticker in Phase 1 or 3.
- Delta does not document the `mark_price` publish interval: if the state flaps to stale on testnet, raise
  `KAVACH_STALE_AFTER_SECONDS` in `.env`.
- Fills on `v2/user_trades` carry no commission, so day P&L excludes fees.
