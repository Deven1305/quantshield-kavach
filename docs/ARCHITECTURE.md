# KAVACH architecture

KAVACH is a pre-trade safety layer in front of Delta Exchange India. In the finals build it is a FastAPI proxy that speaks
Delta's REST API: a bot changes one base URL, KAVACH checks every order with a deterministic Cedar policy and forwards
allowed orders to Delta India testnet, signing them with the testnet key. In production KAVACH would sit inside Delta's
gateway, after Delta's own signature check, so no secret would be shared.

## Components

```
                         OFF THE PATH (nightly / on demand)
  order log + Trade Data --> lanes/fitter --> owner card --(TOTP)--> lanes/compiler --> Cedar entities
                                                                                          |
                         IN THE ORDER PATH (every order)                                  v
  bot / webhook / agent --> [KAVACH proxy: auth -> decision.py -> Cedar] --allow--> Delta testnet (signed)
  copy engine (sim)  ----->        |  deny -> 403 KAVACH_BLOCKED, hold -> 202 held_for_2fa
                                   |  reads: entity store (lanes, lane_mode) + state cache
                         BESIDE THE STREAM                                                ^
  Delta private WS --> state/cache --> watch/telemetry --> forecast + conformal + stress  |
                                                   \--> ladder --> actions/engine --------+ (sets lane_mode,
                                                                   |   cancel-all, flatten via Delta APIs,
                                                                   |   heartbeat fail-safe)
                                                                   +--> alerts (Telegram, dashboard) + herd radar
  every decision/event --> DuckDB + in-process bus --> SSE /kavach/events --> dashboard
```

## Module map

| Module | Responsibility |
|---|---|
| `kavach/config.py` | settings from the environment; refuses to start unless signing targets Delta India testnet |
| `kavach/delta/` | signing, async REST client, weight-based rate limiter, WebSocket client, models |
| `kavach/venue/` | Venue protocol; DeltaTestnetVenue; ReplayVenue (offline simulator on historical candles) |
| `kavach/gateway/` | FastAPI proxy with Delta-compatible routes; `decision.py` builds Cedar requests |
| `kavach/gateway/cedar/` | schema and policies: one permit for approved principals, one forbid per reason code |
| `kavach/state/` | risk state per principal (positions, net delta, day P&L, pace) fed by the private WebSocket |
| `kavach/lanes/` | features, fitter (quantile x margin), templates, compiler (lane to Cedar entities), versioned store |
| `kavach/watch/` | telemetry, forecasts (Toto 2 or EWMA), conformal p-values (ACI, W1-ACAS), market stress, ladder |
| `kavach/actions/` | lane-mode changes, cancel-all, banded and sliced reduce_only flatten, Delta heartbeat |
| `kavach/marketplace/` | mandate learning and the copy-engine simulator (principal = Strategy) |
| `kavach/herd/` | trip patterns, cosine matching against look-alike keys, early warnings |
| `kavach/alerts/` | Jinja templates (en, hi, hinglish), Telegram delivery, TOTP approvals |
| `kavach/agent/` | MCP server with Delta-like tool names routed through the gateway, fake news tool, scripted agent |
| `kavach/sims/` | bots (strangle, grid, normal fleet), scenarios s1/s2/s3, data fetchers |
| `kavach/tools/` | operator scripts such as `check_env` |
| `dashboard/` | Vite + React + TypeScript app fed by Server-Sent Events |

## Rules the design depends on

1. **Only Cedar is in the order path.** `kavach/gateway` imports no model, no network LLM client and nothing from
   `kavach/watch`; models only write flags and state that the gate reads.
2. **Lanes are data, policies are generic.** One permit for approved principals and one forbid per rule; each forbid
   carries `@id("<REASON_CODE>")`. All context values are integers or booleans: contracts, leverage x100, milli-BTC,
   whole rupees, orders per minute. Python computes derived booleans (risk_reducing, in_lane_hours,
   throttle_exceeded); Cedar only compares.
3. **Fail-safe.** If the gate cannot decide (exception, timeout, stale state, Cedar `NoDecision` or evaluation errors),
   risk-increasing orders are refused and risk-reducing orders pass. KAVACH never fails open.
4. **Numbers come from the log.** Every number in an alert, card or the dashboard is read from the event log or the
   state cache, never from model text.
5. **Cancels always pass**; `CloseAllPositions` is held for the owner's TOTP (HTTP 202 `held_for_2fa`).

## Risk-reducing rule (the heart of L3)

An order is risk-reducing if it reduces the absolute size of an existing position in the same product (a `reduce_only`
close, or an opposite-side order no larger than the position), or if it reduces the absolute net portfolio delta in BTC
without adding short option exposure. A perp short that hedges the delta of short puts passes; a duplicate hedge that
overshoots and grows the delta the other way does not; a new short put does not.

## Ladder

| Level | Trigger (defaults, configurable) | Effect | Exit |
|---|---|---|---|
| L1 NUDGE | conformal p-value below the owner's alpha | alert only | automatic after cool-down |
| L2 THROTTLE | pace above lane, or p below alpha/10 for N ticks | token bucket at lane pace | automatic after cool-down |
| L3 RISK-REDUCING | any hard-limit denial, or stress with delta near the cap | only risk-reducing orders pass; open risk-increasing orders cancelled | owner TOTP |
| L4 FLATTEN (opt-in) | day loss at the cap and breach open for 5 s | cancel all open orders, then reduce_only IOC limit orders in a band around mark, in slices | owner TOTP |
| FROZEN_2FA | leaked-key pattern, or owner request | only risk-reducing orders pass | owner TOTP |

## Data (DuckDB) and events

- Tables: `decisions` (with `cedar_us`, `kavach_overhead_us`, `upstream_ms`, Delta and client order ids), `orders`,
  `fills`, `telemetry`, `watch_events`, `ladder`, `actions`, `lanes`, `approvals`, `alerts`, `mandates`, `copy_log`.
- Event bus topics (also streamed over SSE): `decision`, `state`, `watch`, `ladder`, `action`, `alert`, `approval`,
  `herd`, `mandate`, `scenario`, `metrics`.

## Gateway contract (the API between team members)

- Delta-compatible: `POST/PUT/DELETE /v2/orders`, `DELETE /v2/orders/all`, `POST /v2/orders/batch`, `GET /v2/orders`,
  `GET /v2/positions`, `GET /v2/positions/margined`, `GET /v2/products`, `GET /v2/tickers[/{symbol}]`,
  `POST /v2/products/{id}/orders/leverage`, `POST /v2/positions/close_all`.
- KAVACH (all but `/kavach/health` need the admin token):
  - gateway: `GET /kavach/health` (venue, `started_at`), `GET /kavach/events` (SSE; ids are `epoch:seq` and a dashboard
    resumes with `Last-Event-ID` or `?last_event_id=`), `GET /kavach/events/poll?after=&wait=` (the same feed as a
    poll, for a dashboard behind a tunnel that buffers streams), `GET /kavach/metrics`, `GET /kavach/keys`,
    `GET /kavach/decisions`, `GET /kavach/approvals`, `POST /kavach/approvals/{id}` (TOTP);
  - lanes: `GET /kavach/lanes`, `GET /kavach/lanes/{key}/card`, `GET /kavach/lanes/{key}/history`,
    `POST /kavach/lanes/{key}/learn`, `POST /kavach/lanes/{key}/edit`, `POST /kavach/lanes/{key}/approve` (TOTP);
  - watch and ladder: `GET /kavach/watch`, `GET /kavach/watch/{key}/history`, `POST /kavach/watch/{key}/alpha`,
    `GET /kavach/ladder`, `POST /kavach/keys/{key}/resume` (TOTP), `POST /kavach/keys/{key}/mode`;
  - scenarios: `POST /kavach/scenarios/s1` (`speed`, `pace_from`), `POST /kavach/scenarios/s1/stop`,
    `GET /kavach/scenarios/s1`, `POST /kavach/scenarios/s2`, `POST /kavach/scenarios/s3`, `GET /kavach/scenarios/last`
    (each scenario's last run, as published);
  - alerts: `GET /kavach/alerts`;
  - console: `GET /kavach/console/status` (venue, price source, alert channel, 2FA set up, collar), `GET /kavach/market`
    (live watchlist), `GET /kavach/account` (paper account, or testnet balances, positions and open orders, read at most
    every 10 s), `POST /kavach/console/order` and `/cancel` (the order ticket: as an API key, through the same gate),
    `GET /kavach/desk`, `POST /kavach/desk/start`, `/stop` and `/mistake` (the sample desk on live prices),
    `POST /kavach/console/check` (the pre-trade check: the gate's decision for an order that is not sent, each control
    with its numbers, a safer order, a hedge, the live market's warnings, what-ifs), `GET /kavach/console/impact`,
    `GET /kavach/market/options` (the live BTC option chain), `GET /kavach/account/live` (the trader's real Delta
    India account, read with a read-only key).
- Bus topics on `/kavach/events`: `decision` (with `limit_price`, `price_dev_bps`, `collar_bps`), `state`, `metrics`,
  `market` (every 2 s), `watch`, `ladder`, `action`, `alert`, `approval`, `herd`, `mandate`, `scenario`.
- Venues (`KAVACH_VENUE`): `testnet` (signed, Delta India testnet), `paper` (a simulated account filled on Delta India's
  live public prices; unsigned reads only), `dryrun` (offline), `replay` (the crash day), `auto`.
- Denied: HTTP 403 `{"success": false, "error": {"code": "KAVACH_BLOCKED", "reasons": [...], "lane_version": N}}`.
- Auth: bots send `kavach-key: <local token>`; the dashboard uses a separate admin token.

## Real versus modelled

- **Real:** Delta testnet orders and order ids; Cedar decisions and their timings; WebSocket state; the Delta heartbeat;
  Telegram alerts; MCP tool calls; Delta's historical candles for 10 to 11 Oct 2025.
- **Modelled:** fills and slippage in the crash replay; option prices (Black-76 with a scripted IV path); the demo trader
  and her balances; the 50-key fleet; the Marketplace copy engine; the INR conversion rate if Delta does not expose one.
