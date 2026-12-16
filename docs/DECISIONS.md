# Decisions

One entry per decision: date, what we decided, why, and what we considered instead. Newest entries go at the end.
Facts behind these decisions, with sources, are in `docs/RESEARCH_LOG.md`.

## 2026-12-13 Python 3.12, managed with uv
- **Decision:** the project targets Python 3.12 (`requires-python >=3.12,<3.13`) and is managed with uv and one `uv.lock`.
- **Why:** toto-models needs Python 3.12 or newer, every other dependency has 3.12 wheels for Windows and Linux
  (cedarpy included, so no WSL is needed), and uv gives the whole team one fast, reproducible lock.
- **Alternatives:** pip + venv (slower, no cross-platform lock); Python 3.13 (no benefit, some wheels lag).

## 2026-12-13 Our own thin async Delta client on httpx
- **Decision:** `kavach/delta` is our own client: signing, REST, rate limiter, WebSocket.
- **Why:** we must sign the exact body string we send, never resend an order that has no `client_order_id`, account for
  rate-limit weights, and test everything with respx. The official client is a reference for the signing string only.
- **Alternatives:** `delta-rest-client` (synchronous, no control over retries or weights); CCXT (much more surface than we need).

## 2026-12-13 Cedar through cedarpy for the inline gate
- **Decision:** every order is decided by Cedar policies evaluated with cedarpy; the policy set and schema are parsed once
  at start-up (`PolicySet.from_str`, `Schema.from_str`) and reused; reason codes come from each forbid policy's `@id`
  annotation, read from `diagnostics.id_annotations_by_reason` (`diagnostics.reasons` only holds `policy0`-style ids).
- **Why:** deterministic, analyzable policies that decide in microseconds, with no model in the order path.
- **Rule that follows from the research:** Cedar skips a policy whose evaluation errors, so a broken forbid would not
  block. The gate therefore treats `NoDecision` or any entry in `diagnostics.errors` as `CHECK_ERROR_FAIL_SAFE`
  (risk-increasing orders refused, risk-reducing orders allowed), validates policies against the schema at start-up,
  and passes only integers and booleans in the context (a float gives `NoDecision`).
- **Alternatives:** hand-written Python checks (not analyzable, easy to drift); OPA/Rego (another runtime and language).

## 2026-12-13 Testnet-only signing enforced at start-up
- **Decision:** `kavach/config.py` refuses to load unless `DELTA_ENV` is `testnet`, the REST URL is https and the WebSocket
  URLs are wss, and every one of those hosts ends in `.testnet.deltaex.org`. Known production hosts are refused by name
  with a clear message.
- **Why:** a configuration mistake must never reach a real account. An allowlist is stricter than a list of production
  hosts: a typo or a look-alike host is refused too.
- **Alternatives:** a production denylist only (lets unknown hosts through); checking only inside the signer (too late:
  the process should not start at all).

## 2026-12-13 FastAPI proxy that speaks Delta's REST shapes
- **Decision:** the gateway exposes Delta-compatible routes, so a bot switches to KAVACH by changing its base URL.
- **Why:** no bot rewrite for the demo; async; OpenAPI for free.
- **Alternatives:** Starlette alone (more plumbing); a custom SDK for bots (bots would need changes).

## 2026-12-13 DuckDB for logs, lanes and features
- **Decision:** decisions, events, lanes and telemetry are stored in one DuckDB file (Parquet for the crash candles).
- **Why:** one file, fast analytics, nothing to run at the venue.
- **Alternatives:** SQLite (slower analytics); Postgres (a server to operate).

## 2026-12-13 CI on GitHub Actions with pinned actions and a pinned uv
- **Decision:** CI runs ruff and the unit tests on every push and pull request to `main`; `actions/checkout` and
  `astral-sh/setup-uv` are pinned to full commit SHAs and uv to the version that produced `uv.lock`.
- **Why:** reviews get a green check, and CI resolves exactly what the laptops resolve. Tests marked `testnet` or `replay`
  never run in CI (runners are not in India and cannot be whitelisted).
- **Alternatives:** version tags only (mutable); no CI.

## 2026-12-13 Toto 2 is added in Phase 5, not now
- **Decision:** `toto-models` is not a dependency yet; Phase 5 adds it together with a CPU-only PyTorch source.
- **Why:** it pulls PyTorch, whose default Linux wheels bring large CUDA packages; Phase 5 owns forecasting and must measure
  CPU latency anyway (none is published). The EWMA forecaster is always available as the fallback.
- **Alternatives:** add it now (slower CI and a much larger lock for a module that does not exist yet).

## 2026-12-13 Agent tools use the mcp 2.x API
- **Decision:** the agent's MCP server is built with `mcp` 2.x: `from mcp.server import MCPServer` and `@mcp.tool()`,
  and the scripted agent uses `mcp.Client`.
- **Why:** in mcp 2.x `FastMCP` was renamed `MCPServer` and `mcp.server.fastmcp` was removed. Tool names mirror Delta's
  MCP server, so leverage is `set_product_leverage`.
- **Alternatives:** pinning an old 1.x release (stale, unsupported).

## 2026-12-13 Small commits, and pull requests for the order path
- **Decision:** one logical change per commit, pushed as soon as tests and ruff pass. Changes to signing, the REST client,
  the gateway and Cedar policies, risk state, actions, configuration, dependencies and CI go through a branch and a pull
  request reviewed by a teammate before they merge (rebase merge, so the small commits stay visible).
- **Why:** code that can move money, even on testnet, gets a second pair of eyes; everything else keeps moving fast.
- **Alternatives:** everything straight to `main` (fast, but no review of money-moving code).

## 2026-12-13 Dependencies, one line each
- **Decision:** the whole stack is added now in one reviewed change, pinned to the latest release on PyPI on 13 Dec 2026
  (exact `==` pins in `pyproject.toml`; `uv.lock` pins everything else).
- **Why:** one dependency review instead of one per phase, and every teammate resolves exactly the same versions.
- Runtime:
  - `fastapi`, `uvicorn`: the gateway proxy and its ASGI server.
  - `httpx`: async HTTP client for Delta's REST API, mockable with respx.
  - `websockets`: Delta's private and public WebSocket feeds.
  - `pydantic`, `pydantic-settings`: typed payloads and the testnet-only settings.
  - `cedarpy`: Cedar policy evaluation for the inline gate.
  - `duckdb`: decision log, lanes, telemetry and features in one file (2.0 API: read query results with `fetchall()`).
  - `numpy`, `pandas`, `scipy`: lane fitting, telemetry features, conformal maths, market stress.
  - `jinja2`: alert templates in which every number comes from the event.
  - `pyotp`: TOTP for owner approvals and resume.
  - `segno` (added 16 Dec 2026): draws the owner-2FA QR code, so adding KAVACH to an authenticator app is one scan
    instead of typing a 32-character key. Pure Python, no dependencies of its own.
  - `mcp`: the agent's MCP server and the scripted MCP client.
- Development: `pytest` and `pytest-asyncio` (tests, including async code), `respx` (mocks Delta's HTTP API),
  `hypothesis` (property tests for risk logic), `ruff` (lint and format), `mypy` (lenient type checks).
- **Alternatives:** adding each dependency in the phase that first needs it (more pull requests, versions drift apart).

## 2026-12-13 Lane routes are mounted by the server, outside the gateway package
- **Decision:** the lane card, learn, edit and approve routes live in `kavach/lanes/api.py`; `kavach/server.py` mounts
  them with `create_app(routers=...)`. They reuse the gateway's error format and admin check, and they reach the gate only
  by swapping a compiled lane into the entity store.
- **Why:** the order path stays free of lane-learning code (numpy, the lane store), and the gate sees a new lane as one
  atomic swap. The change still went through a pull request because it changes the gateway API.
- **Alternatives:** routes inside `kavach/gateway` (the order path would import the fitter and the lane store).

## 2026-12-13 Seed lanes are approved automatically; learned lanes need the owner's TOTP
- **Decision:** on a first run each principal's seed lane is stored as approved v1 (approved_by `seed`); every learned or
  edited lane is a draft until the owner approves it with a current TOTP code, and it is validated against the real
  policies before it is recorded as approved.
- **Why:** the gate is never without a lane, and nothing learned or edited reaches it without the owner's second factor.
  A lane that would make a policy error (Cedar skips an erroring policy) is never published.
- **Alternatives:** starting with no lane (every order, including risk-reducing ones, would be refused until approval).

## 2026-12-13 Toto 2 runs in its own process, with its own lock
- **Decision:** the optional Toto 2 forecaster is a separate uv project, `forecast_worker/` (toto-models 1.0.0, torch
  2.15.0 from the PyTorch CPU index, 67 locked packages). The watcher starts it as a subprocess that answers JSON lines;
  the main environment never installs torch. `uv sync --project forecast_worker` installs it once.
- **Why:** toto-2 requires gluonts, which pins pandas below 3, and the main environment uses pandas 3.1.2. A separate
  process also keeps model inference (37 to 160 ms a batch on this laptop) away from the server's event loop, and a
  crashed or slow model only makes the watch fall back to the EWMA.
- **Alternatives:** pandas 2 everywhere (a step back for the main stack, for an optional model); torch inside the
  server (a large install, and inference competing with the order path for the interpreter).

## 2026-12-13 matplotlib, for the calibration plot only
- **Decision:** matplotlib 3.11.2 is a development dependency, used by `kavach/tools/calibration.py` to draw
  `docs/calibration.png`.
- **Why:** the plot is made offline and committed; nothing the server runs imports matplotlib.
- **Alternatives:** a hand-written SVG (more code for one chart).

## 2026-12-13 The W1-ACAS port: what we kept and what we changed
- **Kept from IBM's code:** weights by recency, the weighted-rank p-value, AdamW (lr 1e-3, weight decay 0.01) on the
  exact 1-Wasserstein loss over the last 10 scores after every score, two optimiser steps per update (what the code does,
  whatever its `n_epochs` argument says), the projection's constraint set, the proximity prior.
- **Changed:** ties count as at least as extreme, not as less extreme: our feature floors make equal scores common, and
  with the reference's rule a score tying the running maximum gets p = 0 (13.9% alarms at alpha 0.01 on the normal fleet).
  The projection is exact (bisection) instead of iterative. One score per key (the largest per-feature deviation in
  forecast-spread units, |y - p50| / scale as the build guide asks) instead of per-feature p-values combined with the
  Cauchy rule, which is not calibrated when conformal p-values can be exactly 0. The first ceil(1/alpha) scores only
  calibrate and give no p-value (the reference reports in-sample p-values for them). Alarm when p < alpha.
- **Why:** an owner-chosen false-alarm budget has to hold on our own telemetry, which is discrete and full of ties;
  on continuous scores every change gives the reference's numbers.
- **Alternatives:** randomised tie-breaking (exactly uniform p-values, but alarms that are not reproducible).

## 2026-12-13 Market stress uses the logarithm of realized volatility, on mark prices
- **Decision:** stress compares the log of 5-minute realized volatility of the mark price with its trailing 24 hours
  (z > 3), plus the 30-minute drawdown (> 5%) and the spread against its hourly median (> 4x). Flat windows (zero
  volatility) stay out of the baseline.
- **Why:** realized volatility is right-skewed; the raw z-score fired for 21 to 32 minutes on each calm October day, the
  log z-score never did and still fired at 20:52 UTC on the crash day. Mark prices drive P&L and liquidations and move
  every second; flooring flat windows would let an arbitrary floor decide the baseline.
- **Alternatives:** a robust (median and MAD) z-score of raw volatility (still skewed); traded-price candles (more flat
  windows).

## 2026-12-13 The watcher runs in the server process, with its numpy work in a thread
- **Decision:** the watcher is an asyncio task in the server (outside the gateway package). Reads of the state cache and
  publishing stay on the event loop; scoring runs in a worker thread; the watch log writes in batches off the loop; Toto
  runs in its own process.
- **Why:** one process keeps the demo simple and lets the watcher read the state cache directly; moving the numpy work
  off the loop cut the loop time per tick from about 6 ms to about 1.2 ms for four keys.
- **Alternatives:** a separate watcher process (needs a channel for state and for the ladder's mode changes).

## 2026-12-14 The dashboard: Vite, React, TypeScript, Tailwind and Recharts behind the dev server's proxy
- **Decision:** `dashboard/` is a Vite app in React and TypeScript with Tailwind and Recharts, pinned exactly in
  `dashboard/package.json` and locked by `package-lock.json`. It reads the server's event stream and REST routes through
  the Vite dev server's proxy, which adds the admin token on the server side (read from the repository's `.env` with
  `loadEnv`), so the token is never in the page or the bundle. CI type-checks and builds it on Node 20.20.2.
- **Why:** the stack the build guide names; one command serves it on the demo laptop; the charts the panels need (lines,
  bands, reference lines and markers) come with Recharts; a token in the browser could be read by anyone at the venue.
- **Dependencies (one line each):**
  - react and react-dom 19.3.1: the UI.
  - recharts 3.11.3: the scenario, net delta, forecast band and p-value charts.
  - vite 8.4.2 and @vitejs/plugin-react 6.3.1: the dev server with its proxy, and the production build.
  - typescript 7.0.2: type-checks the app (`npm run typecheck`, part of `npm run build`).
  - tailwindcss and @tailwindcss/vite 4.3.5: layout utilities.
  - @types/react 19.3.3 and @types/react-dom 19.3.0: React's types for TypeScript.
  - actions/setup-node v7.2.0 in CI, pinned by commit like the other actions.
- **Alternatives:** a page served by FastAPI in plain JavaScript (no chart library); Plotly (heavier, harder to theme);
  a `VITE_` variable for the token (Vite puts those in the client bundle).

## 2026-12-14: paper trading on live Delta India prices

- **Decision:** add `KAVACH_VENUE=paper`, a simulated account filled on Delta India's live public tickers. It reuses
  the replay simulator's matching, margin and fees (market orders at the live touch, resting limits when the live
  mark crosses), and the same tickers feed the gate's state cache. `auto` keeps its meaning.
- **Why:** the judges should see KAVACH on a real market, not only replays. Paper mode needs no keys, so it works from
  any network, and it is the fallback if the venue's IP cannot be whitelisted for the testnet key. Production is touched
  only by unsigned public GETs (rule 1), through a client that has no keys.
- **Alternatives:**
  - the public WebSocket (faster, but a second socket client and its reconnect logic for a display feed);
  - testnet only (no fallback at the venue);
  - fixed dry-run prices (not real data).

## 2026-12-14: a price collar in the gate

- **Decision:** `PRICE_OUTSIDE_COLLAR` refuses a limit more than `KAVACH_PRICE_COLLAR_BPS` (default 200) through the
  live mark, on perpetuals and futures. Risk-reducing orders pass, and it is not a hard limit for the ladder.
- **Why:**
  - every pre-trade standard lists a price collar next to the size limit (FIA, MiFID II RTS 6 art. 15,
    SEC 15c3-5(c)(1)(ii));
  - Delta's own band is about 5% each side, so a 2% collar stops a typo'd price Delta would accept;
  - options are excluded because their prices sit far from their marks legitimately.
- **Alternatives:**
  - a per-lane collar (needs a lane schema change: later);
  - relying on Delta's band.

## 2026-12-14: a product console instead of one stage page

- **Decision:** the dashboard becomes a web app:
  - a landing page;
  - a console with overview, order activity, portfolio, markets, bots and keys, guardrails, alerts and approvals,
    crash replays and system health;
  - an order ticket, a pause-all kill switch, and a sample desk that trades live prices and makes five classic bot
    mistakes on demand.

  One provider holds the event stream and the polls, and a hash router needs no server routes. No new dependency.
- **Why:** the finals judge a product. The stage page showed simulations only, while the console shows what a trader
  would use every day, on live data, with the replays as a lab.
- **Alternatives:**
  - react-router (a dependency for nine routes);
  - a server-rendered site;
  - keeping one long page.

## 2026-12-14: a pre-trade check, and reading the trader's real account

- **Decisions:**
  - A dry-run check of any order (`check_order`) behind a "Check an order" page. It explains every control, suggests a
    safer order the gate re-checks and passes, offers a hedge, warns from the live book and option smile, and runs
    what-ifs on a copy of the state.
  - Rule 1 is narrowed, not dropped. Orders still go only to testnet. On real Delta India KAVACH may sign GETs with a
    read-only key, to show the trader's real account.
- **Why:** the prototype guidelines (and the organisers' answers) ask for Delta's real APIs with our own key, live
  data, and real code that places, resizes, hedges or blocks orders, while real-money trades are not required. A
  judge must be able to change an input and see the decision change.
- **How the read-only path is held:**
  - the client is built read-only and refuses non-GET;
  - the signer allows production only for a GET from such a client, and only `api.india.delta.exchange`;
  - Delta enforces the key's Read Data permission;
  - tests cover all three refusals.
- **Alternatives:**
  - testnet only (no real account in the journey);
  - a trading key on production (real money at risk, which the organisers say is not required).

## 2026-12-14: one public link without a new auth system

- **Decision:** `npm run start` serves the built console with the same server-side proxy as development. A public
  host must be named in `KAVACH_PUBLIC_HOSTS`. It runs on a VM in India (or the laptop as a backup) behind Tailscale
  Funnel or an HTTPS proxy.
- **Why:** the submission needs a link judges can open and use straight away, and Delta's keys only work from a
  whitelisted Indian IP. Reusing the proxy keeps the admin token off the browser with no new login code.
- **Alternatives:**
  - serving the app from FastAPI with a passcode session (a change to the gateway's auth, more to review);
  - a hosted platform abroad (its IP cannot be whitelisted);
  - a Cloudflare quick tunnel, dropped on 14 Dec: Cloudflare's docs say quick tunnels do not support Server-Sent Events,
    which the console's live feed uses.
