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

