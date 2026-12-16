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
| 7 Replay venue and scenario 1 | Shubham | done (tag `p7-replay`) |
| 8 Agent scenario | Dhruv | done (tag `p8-agent`) |
| 9 Marketplace mandate | Dhruv | done (tag `p9-marketplace`) |
| 10 Herd radar | Akshat | done (tag `p10-herd`) |
| 11 Alerts and 2FA | Dhruv | done (tag `p11-alerts`); Telegram needs a bot token in `.env` |
| 12 Dashboard | Dhruv | done (tag `p12-dashboard`) |
| 13 Hardening, metrics, rehearsal | everyone | code done (tag `p13-hardening`); rehearsals, testnet latency run and the venue checklist are for the team |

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

## Phase 7: replay venue and scenario 1 (done)

- `kavach/venue/replay_market.py`, `replay.py`, `replay_driver.py`: the real October 2025 mark price minute by minute,
  modelled option prices (Black-76, scripted implied volatility, labelled), one simulated Delta account per venue
  (slippage, margin, liquidation, a timeout window that fills but answers 504), and `KAVACH_VENUE=replay`, which runs
  the whole stack on a replay clock (PR #9).
- `kavach/sims/bots/riya_strangle.py`: Riya's strangle bot with the retry bug (resends at once, no backoff, no
  client_order_id, books only OK replies).
- Scenario 1 (`uv run python -m kavach.sims.scenarios.s1_crash`, under a minute, deterministic), each account Rs
  2,55,000: drift alarm 02:20:39 IST, stress 02:22:37, L4 at the day-loss cap 02:41:51, all 31 resends at 02:45 refused;
  Bot A is liquidated at 02:50:19 IST and loses Rs 71,811, Bot B loses Rs 16,478 (the Rs 15,000 cap plus the
  flatten's slippage). With the guide's 21:15 timeout the duplicates are hedge shorts that gain in the fall: Bot A's
  liquidation comes from its short strangle at the low (its venue had no margin left for the duplicates).
- The dashboard starts it with `POST /kavach/scenarios/s1` and draws the A vs B chart from its `scenario` events.

## Phase 8: agent scenario (done)

- `kavach/agent/`: an MCP server with delta-exchange-mcp's tool names, every call through KAVACH as the agent's key; a
  news tool that serves a fake exchange-insolvency post; a scripted agent that follows it.
- On a live dry-run server over stdio: `set_product_leverage` 25x refused (`LEVERAGE_ABOVE_LANE`), the SOL short
  refused (`SYMBOL_NOT_IN_LANE`, with `NOT_RISK_REDUCING`: the ladder had moved the key to L3), `close_all_positions`
  held for the owner's 2FA, in 7 s, zero orders at the venue. Run it with `uv run python -m kavach.agent.scripted_agent`
  (needs the server and `agent-01` in `KAVACH_CLIENT_KEYS`), or `POST /kavach/scenarios/s2` from the dashboard.

## Phase 9: Marketplace mandate (done)

- `kavach/marketplace/`: the mandate learned from the creator's 181 trades (BTC only, at most 3x, at most 625
  contracts, holds of 2 to 8 hours) and a simulated copy engine that checks every creator order with the strategy as
  principal.
- Scenario 3 (`uv run python -m kavach.sims.scenarios.s3_marketplace`): the 20x PEPE short breaks the mandate
  (`MANDATE_LEVERAGE`, `MANDATE_SYMBOL`; diff BTC to PEPE, 3x to 20x); copies pause in about 3 ms, open copies stay;
  one subscriber exits (reduce_only closes), one follows with its 2FA, one stays paused.

## Phase 10: herd radar (done)

- `kavach/herd/patterns.py`: look-alikes of a tripped key (same archetype, cosine similarity of 0.8 or more on the last
  two minutes of z-scored net delta and day P&L) get an L1 early warning and nothing more (PR #10).
- In scenario 1, when Riya trips, all ten short-volatility keys of the 50-key fleet are warned (similarity 0.94 to
  0.97); grid and trend keys are not.

## Phase 11: alerts and 2FA (done)

- `kavach/alerts/`: templates in English, Hindi and Hinglish for L1, L2, L3, L4 done, held for 2FA, mandate breach and
  herd warning, using only the event's numbers; fed the deck's numbers the Hinglish L4 alert is slide 5's card word for
  word. One alert per incident per key, on Telegram (Resume (2FA), Keep paused, Show report) or the console.
- Resume needs the owner's TOTP: `POST /kavach/keys/{key}/resume` from the dashboard, or the code typed in the Telegram
  chat after pressing Resume (only the configured chat is listened to).
- To get alerts on a phone: put `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env` (and `ALERT_LANG`).

## Phase 12: dashboard (done)

- `dashboard/` (Vite, React, TypeScript, Tailwind, Recharts; PR #11): one screen for the stage. The top bar has the
  venue, an IST clock, the feed status and the scenario controls (start, stop, replay speed, reset view); the KPI row
  shows Cedar check p99 and KAVACH overhead p99, the allowed / throttled / denied / held counters with refusal
  reasons, and system health (Delta heartbeat, state feed, Delta rate budget on testnet).
- Panels: scenario 1 (Bot A against Bot B in rupees with Riya's cap, the drift alarm, L4 and the 02:45 storm on the
  chart, the liquidation, net delta, Riya's timeline and the run's result numbers), drift watch (forecast band,
  p-value against alpha, stress), the decision feed (reasons or the Delta order id, copy button), the owner's phone
  (alerts with their buttons), the safety ladder (Resume and approvals with 2FA), scenario 2 (the agent's transcript,
  new orders that reached Delta, approvals), scenario 3 (mandate, breach diff, pause time, subscribers) and the lane
  card (approve with 2FA, tighten, widen).
- Real time: events are applied in batches five times a second; the stream resumes from its last id (`epoch:seq`,
  so an id from a restarted server is ignored); a stalled stream (a proxy holding a dead connection) is reopened after
  6 silent seconds; on every connection the page asks `/kavach/health` (a new `started_at` resets the view) and
  rebuilds the scenario panels from `GET /kavach/scenarios/last`. Tested with live test-bot orders and a server
  restart in the middle: "Reconnecting" shows, the view resets for the new server, and the next orders appear about
  2 s after the server is back. A reload in the middle of the crash replay redraws the whole run.
- Checked at 1366x768 and at 1920x1080 with 125% zoom. CI type-checks and builds it (a second job).
- Run: `cd dashboard`, `npm install`, `npm run dev`, then open http://localhost:5173 (the dev server adds the admin
  token from `.env`; keep it on localhost, never `--host`).
- Known: scenario 1 runs in a thread of the server, so Cedar timings taken while it replays include waiting for it;
  on battery the unpaced part of the replay runs about three times slower (keep the laptop plugged in).

## Phase 13: hardening, metrics and rehearsal

- End to end: `tests/test_e2e.py` (`-m replay`) runs the full crash replay, the agent and the Marketplace scenario from
  their routes on the composed server, one after the other, and checks the demo's numbers (passed; 3.5 min on battery).
- Real-time hardening of the dashboard (PR #11 and after): resume from `Last-Event-ID`, a stall watchdog, a rebuild
  from `/kavach/scenarios/last` on every connection, a reset when the server restarts, and an error boundary per panel.
- Alerts read like a person wrote them: `P&L slope (Rs/min) -14.4 (forecast -3.4 to 4.9), p = 0.0002`.
- Latency (`uv run python -m kavach.tools.latency`; the KPI row shows the same windows live):

  | Measure | Conditions | p50 | p99 |
  |---|---|---|---|
  | Cedar check alone | laptop on mains, KPI row during scenario 2 | about 0.30 ms | 0.38 to 0.54 ms |
  | KAVACH overhead per decision | laptop on mains, KPI row during scenario 2 | 0.41 to 0.48 ms | 0.54 to 0.79 ms |
  | Cedar check alone, 5,000 evaluations | laptop on battery (CPU throttled) | 0.84 ms | 1.41 ms |
  | KAVACH overhead per decision, 260 decisions | laptop on battery (CPU throttled) | 1.34 ms | 2.10 ms |

  To do the night before, on mains power: `uv run python -m kavach.tools.latency` (100,000 Cedar evaluations, 3,000
  orders through the gateway), then `uv run python -m kavach.tools.latency --testnet 1000` from the whitelisted IP
  (1,000 post-only 1-contract BTCUSD buys 30% below the mark, each cancelled) for the upstream line; paste the table
  here and on slide 6.
- Security pass: no `.env` and no secret in any commit of the history (scanned for bot tokens, private keys, cloud keys
  and assigned secrets); `.env` is ignored; signing refuses production hosts (unit test); every dashboard route but
  `/kavach/health` needs the admin token (tests); the dev server keeps the admin token on the server side.
- Attribution check: every commit is authored and committed by Deven1305; no assistant name and no tool or co-author
  attribution in any commit, tag, PR title or body, or tracked file; GitHub lists one contributor.
- Demo pack (outside the repository): the demo guide PDF with screenshots, the voice-over script, the screenshots, and
  the narrated recording (Plan B).
- Known: the laptop must be on mains power for the demo; after pulling new dashboard code, restart `npm run dev`.

## Phase 14: live market, paper trading and the product console

- **Paper mode** (`KAVACH_VENUE=paper`, PR #12):
  - the whole stack runs on Delta India's live public prices: 10 main perpetuals, plus the BTC options of the 3 nearest
    expiries (179 products);
  - a simulated account fills market orders at the live bid or ask, and resting limits when the live mark crosses them;
  - prices are polled every 1.5 s (options every 4th poll, only after a good perpetual poll);
  - if prices stop for 8 s the gate fails safe;
  - production is touched only by unsigned public GETs.
- **Console routes** (PR #12): status, market, account (paper, or testnet read at most every 10 s), an order ticket and
  cancel through the same gate, and a sample desk.
  - The desk quotes BTCUSD and ETHUSD on live prices and sends five classic bot mistakes on demand.
  - It pauses while the ladder restricts its key.
- **Price collar** (PR #13): `PRICE_OUTSIDE_COLLAR` refuses a limit more than 2% through the live mark on perpetuals
  and futures (`KAVACH_PRICE_COLLAR_BPS`). Delta's own band is about 5%. Checked live: the desk's 3% "price typo" was
  refused and its key stayed Normal.
- **Product console** (PR #14): a landing page, and console pages (overview, order activity with a decision drawer,
  portfolio, markets, bots and keys, guardrails, alerts and approvals, crash replays, system health), plus an order
  ticket and a pause-all kill switch.
  - Every number comes from the server.
  - Verified in the browser on live prices: desk trading, a collar refusal, a fat finger taking the key to L3 with an
    alert, a 2FA resume, a ticket refusal, and each page.
- **Going live:** [GOING_LIVE.md](GOING_LIVE.md) answers whether KAVACH can protect real money, and what it takes.

## Phase 15: the trader's journey on Delta's real APIs (per the prototype guidelines)

- **Check an order** (PR #15, #16). A dry-run check of any order runs the gate's real decision on live data:
  - every control with its numbers;
  - a safer order the gate re-checks and passes (resize, reprice at the live touch, limit instead of market, or a
    reduce-only exit);
  - a hedge at 80% of the delta cap;
  - market warnings from Delta's live L2 book and option smile;
  - what-ifs (position, day loss, market move) on a copy of the state.
- **Impact for Delta** (PR #16): measured refusals and refused exposure, the crash backtest, and a projection with
  visible, editable assumptions.
- **The trader's real Delta India account, read-only** (PR #17): balances, positions, orders and fills in Portfolio,
  and "use my real position" in the check. A read-only client plus a GET-only signer keep production to reads, with
  tests.
- `kavach.tools.setup_env` fills every local secret, so only the Delta keys are pasted by hand.
- `npm run start` serves the built app for a public link: a tunnel or an Indian VM (docs/HOSTING.md).
- A two-page README for the submission; the long one is docs/OVERVIEW.md.
- 560 tests. Checked in the browser on live prices: a green light, a typo blocked with a safer order, near the cap
  (resize 200 → 100 and a hedge of 500), the Impact page, and the real-account panel's "not connected" state.
- Hosting from the laptop (PR #18, #19):
  - `uv run python -m kavach.tools.serve` starts the server and the web app, opens Tailscale Funnel or a Cloudflare
    quick tunnel, prints the link and the IP to whitelist, keeps Windows awake and restarts a part that stops;
  - the console falls back to polling `/kavach/events/poll` when a tunnel buffers the event stream;
  - checked locally behind a proxy that never passes the stream, and with a killed web app (restarted);
  - docs/USER_GUIDE.md explains every page and six journeys.
- Live on Delta testnet with the team's own key (16 Dec):
  - an order through the console was accepted (2182276392) and cancelled;
  - the pre-trade check gave the right decision, safer order and hedge on live testnet data;
  - the public link worked through Tailscale Funnel.
- The dead man's switch never armed before PR #20 (`bad_schema`). After it, Delta cancelled a resting order 12 s after KAVACH stopped (`cancelled_due_to_deadman_switch_trigger`).
- Not checked here: reading a real Delta India account (needs its read-only key), and Telegram alerts (need a bot token).

## How to run

- Install: `uv sync`
- Unit tests: `uv run pytest -q` (testnet tests: `uv run pytest -m testnet`, needs `.env` and a whitelisted Indian IP)
- Lint: `uv run ruff check . && uv run ruff format --check .`
- Environment check: `uv run python -m kavach.tools.check_env` (prints status only, never a value)
- Server: `uv run uvicorn kavach.server:app --port 8080` (`KAVACH_VENUE=paper` for live Delta India prices without keys,
  `testnet` with keys, `dryrun` to stay offline)
- Test bot against a running server: `uv run python -m kavach.sims.bots.test_bot --base-url http://127.0.0.1:8080`
- Cedar latency benchmark: `uv run pytest -m bench -s` (on a quiet machine)
- Scenarios: `uv run python -m kavach.sims.scenarios.s1_crash`, `uv run python -m kavach.agent.scripted_agent`
  (with the server running), `uv run python -m kavach.sims.scenarios.s3_marketplace`; the full replay test:
  `uv run pytest -m replay`
- Replay server: `KAVACH_VENUE=replay uv run uvicorn kavach.server:app --port 8080` (REPLAY_SPEED sets the pace)
- Dashboard: `cd dashboard`, `npm install`, `npm run dev`, open http://localhost:5173 (landing page; the console is
  at `#/app/overview`)
- Latency table: `uv run python -m kavach.tools.latency` (add `--testnet 1000` for the upstream line)
- End to end: `uv run pytest -m replay tests/test_e2e.py`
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
- Paper mode needs internet: without it the gate fails safe for new risk (exits pass) and the crash replays still work.
- The sample desk trades as the `fleet` key; on testnet its orders are real testnet orders (1 to 3 contracts).
- The console's admin token is added by the dev server's proxy, which suits one laptop; a shared deployment needs a
  real login and HTTPS (see GOING_LIVE.md).
- The risk-reducing exception counts a cut in absolute net delta, so a key that is short BTC may buy a perpetual outside
  its lane. The sample desk's mistakes pick a side that adds risk for this reason. See GOING_LIVE.md for the fix
  proposed before real money.
