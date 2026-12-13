# Progress

What works, how to run it, and known gaps. Updated at the end of every phase.

| Phase | Owner | Status |
|---|---|---|
| 0 Bootstrap and research | everyone | done (tag `p0-bootstrap`) |
| 1 Delta client | Shubham | done (tag `p1-delta-client`); live testnet smoke still to run |
| 2 Gateway proxy and Cedar gate | Deven | done (tag `p2-gateway`); testnet acceptance still to run |
| 3 Risk state cache | Deven | done (tag `p3-state`); live testnet session still to run |
| 4 Lane learning, compiler, owner approval | Akshat | done (tag `p4-lanes`) |
| 5 Drift watch | Akshat | done (tag `p5-watch`) |
| 6 Ladder and actions | Deven | done (tag `p6-actions`); testnet acceptance still to run |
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

## Phase 4: lane learning, compiler and owner approval (done)

- `kavach/sims/data/shadow_week.py`: seeded, modelled history: Riya's strangle bot (1,421 orders over 7 days), a fleet of
  50 keys plus quiet keys, and the Marketplace creator's 90-day history.
- `kavach/lanes/`: features, fitter (99th percentile x 1.25, rounded down to the lot; under 30 orders the archetype
  template), templates, compiler (every lane is validated against the real Cedar policies before it is published),
  versioned DuckDB store (draft, approved, superseded; an approval is one transaction), the owner's lane card, the lane
  service and its admin routes, and the CLI (approval path merged through PR #5).
- Acceptance: Riya's learned card reads BTC weekly options; perpetuals only to hedge; at most 2 lots (200 contracts) per
  order; at most 0.30 BTC; at most 20 orders a minute; Rs 15,000 set by the owner. Its only change from the seed lane is
  leverage 10x to 6.25x. Once approved with the owner's TOTP the gate enforces it at once (7x leverage is then
  `LEVERAGE_ABOVE_LANE`), and the approved lane survives a restart.
- On a first run every seed lane is stored as approved v1, so the gate is never without a lane; Riya's learned lane
  waits on the card as v2 until the owner approves it.
- Try it offline: start the server with `KAVACH_VENUE=dryrun`, then
  `uv run python -m kavach.lanes.cli show --key riya-7f2a` and
  `uv run python -m kavach.lanes.cli approve --key riya-7f2a --version 2 --code <current TOTP>`.

## Phase 5: drift watch (done)

- `kavach/watch/`: per-key telemetry every second (pace, cancel ratio, error rate, mean order size, net delta, P&L
  slope); forecasts from an EWMA band or Toto 2 (`Datadog/Toto-2.0-4m`, in its own process from `forecast_worker/`,
  falling back to the EWMA if it is missing, fails or is slow); conformal p-values from a port of IBM's W1-ACAS (or ACI)
  against the owner's alpha; market stress from mark prices; the watcher runs in the server and publishes `watch`
  events (PRs #6 and #7).
- Calibration on the normal fleet (53 modelled keys, 7 days, `docs/calibration.png`): at alpha 0.001 / 0.005 / 0.01 /
  0.05 the alarm rate is 0.0006 / 0.0028 / 0.0058 / 0.0351 with W1-ACAS and 0.0010 / 0.0048 / 0.0096 / 0.0493 with ACI.
- Stress on the real October 2025 mark prices: off on 8 and 9 October, on at 20:52 UTC on 10 October (02:22 IST).
- Crash replay (scenario 1, Phase 7): Riya's p-value falls under alpha at 02:20:39 IST and stress turns on at 02:22:37.
- Toto on this laptop's CPU: 37 ms for a 4-key batch; the worker takes about 30 s to start (imports), the watch uses
  the EWMA meanwhile. Install it once with `uv sync --project forecast_worker`; check it with `uv run pytest -m model`.

## Phase 6: ladder and actions (done)

- `kavach/watch/ladder.py` and `kavach/actions/`: L1 to L4 and FROZEN_2FA from watch alarms, gate denials and day loss;
  the mode goes into the gate first, then side effects (L2 token bucket at the lane pace, L3 and FROZEN_2FA cancel open
  orders that are not reduce_only, L4 flatten in banded, sliced reduce_only orders through the gate, options first);
  Delta's heartbeat acknowledged only while the watcher ticks; owner routes (PR #8).
- Offline acceptance: forced L3 makes a new short put fail with `NOT_RISK_REDUCING` while a reduce_only close passes;
  L4 closes a position in four banded slices; the heartbeat stops acknowledging when the watcher stops ticking.
- Testnet acceptance (keys and a whitelisted Indian IP): force L3 and L4 on a 1-contract position with
  `POST /kavach/keys/{key}/mode` (L4 needs your TOTP), and stop the server with an open post-only order: Delta should
  cancel it within the 15 s heartbeat TTL.

## How to run

- Install: `uv sync`
- Unit tests: `uv run pytest -q` (testnet tests: `uv run pytest -m testnet`, needs `.env` and a whitelisted Indian IP)
- Lint: `uv run ruff check . && uv run ruff format --check .`
- Environment check: `uv run python -m kavach.tools.check_env` (prints status only, never a value)
- Server: `uv run uvicorn kavach.server:app --port 8080` (`KAVACH_VENUE=dryrun` to stay offline)
- Test bot against a running server: `uv run python -m kavach.sims.bots.test_bot --base-url http://127.0.0.1:8080`
- Cedar latency benchmark: `uv run pytest -m bench -s` (on a quiet machine)
- Lane card without a server: `uv run python -m kavach.lanes.cli learn --key riya-7f2a`
- Drift watch: `GET /kavach/watch` (status and latest readings), `GET /kavach/watch/{key}/history`; offline stress
  report: `uv run python -m kavach.watch.run`; calibration: `uv run python -m kavach.tools.calibration --replot`
- Ladder: `GET /kavach/ladder`, `POST /kavach/keys/{key}/resume` (TOTP), `POST /kavach/keys/{key}/mode`
- Lanes on the running server (admin token from `.env`): `uv run python -m kavach.lanes.cli show --key riya-7f2a`,
  `... edit --key riya-7f2a --set max_size=100`, `... approve --key riya-7f2a --version 3 --code <current TOTP>`

## Known gaps

- Toto 2 CPU latency is not published; Phase 5 measures it (EWMA is the fallback).
- The heartbeat `default_ttl` field appears in one docs example only; check it on testnet in Phase 6.
- The REST ticker's mark-IV field is not named in the docs (the WebSocket `ticker` has `qiv`); check a live testnet
  option ticker in Phase 1 or 3.
- Delta does not document the `mark_price` publish interval: if the state flaps to stale on testnet, raise
  `KAVACH_STALE_AFTER_SECONDS` in `.env`.
- Fills on `v2/user_trades` carry no commission, so day P&L excludes fees.
- TOTP codes are not single-use: a code works for its whole window (the admin token is still required as well).
- The watch calibrates on its first ceil(1/alpha) ticks per key: about 17 minutes at the default alpha 0.001 per
  second, during which it shows `calibrating` and raises no alarm.
- L3 and FROZEN_2FA cancel by contract type on the Delta account: one key per account is assumed.
- Lane history lives in the same DuckDB file as the decision log (`data/kavach.duckdb` by default); delete it to start
  again from the seed lanes.
