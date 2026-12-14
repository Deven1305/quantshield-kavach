# KAVACH

**A pre-trade safety layer for automated trading on Delta Exchange India.** KAVACH learns a *lane* of normal behaviour
for every API key and a *mandate* for every Algo Marketplace strategy. It checks every order against them with a
deterministic Cedar policy before the order reaches Delta. Beside the order stream it watches for drift, and it
explains every block it makes.

Team QuantShield: Deven Mahajan, Shubham Chavan, Akshat Kumar and Dhruv Kothari. Built for the Delta × Techfest (IIT
Bombay) finals on 17 December 2026, and run live on Delta India **testnet**.

## In one picture

```mermaid
flowchart LR
  subgraph clients["Who sends orders"]
    bot["Trading bot<br/>(Delta REST shape)"]
    agent["AI agent<br/>(MCP tools)"]
    copy["Marketplace copy engine<br/>(strategy as principal)"]
  end
  subgraph kavach["KAVACH"]
    gate{"Cedar gate<br/>lane or mandate,<br/>one rule per reason code"}
    state[("State cache<br/>positions, net delta,<br/>day P&L, pace")]
    watch["Drift watch<br/>forecast band and<br/>conformal p-value"]
    ladder["Safety ladder<br/>L1 nudge, L2 throttle,<br/>L3 risk-reducing, L4 flatten"]
    side["Actions, herd radar,<br/>alerts (Telegram), 2FA"]
  end
  bot --> gate
  agent --> gate
  copy --> gate
  state --> gate
  gate -- "allow" --> delta["Delta India testnet"]
  gate -- "deny: 403 KAVACH_BLOCKED with reasons<br/>hold: 202 held for 2FA" --> bot
  delta -- "WebSocket: orders, fills, positions" --> state
  state --> watch --> ladder
  ladder -- "lane mode" --> gate
  ladder --> side
  gate -- "every decision (SSE)" --> ui["Dashboard"]
```

## What it does

- **Learns a lane per key**: the symbols a key trades, its sizes, leverage, pace, order types and hours, fitted from its
  own orders. The owner sees the lane as a card, approves it with a TOTP code, and it is compiled into Cedar entities.
- **Checks every order before Delta**: one permit and one forbid per reason code. A denied order gets HTTP 403
  `KAVACH_BLOCKED` with its reasons; close-all is held for the owner's 2FA (HTTP 202). If the gate cannot decide, it
  refuses risk-increasing orders and lets risk-reducing ones through. It never fails open.
- **Watches beside the stream**: per-key telemetry against a forecast (Toto 2, or an EWMA fallback). Conformal p-values
  (W1-ACAS, ACI) are compared against the owner's false-alarm budget, together with market-stress signals.
- **Climbs a safety ladder**: L1 nudge, L2 throttle, L3 risk-reducing only, L4 flatten (opt-in, like a stop-loss) and
  Frozen. Raising a level is automatic; every way back needs the owner's 2FA code.
- **Also**: a herd radar that warns look-alike keys (a warning only), alerts in English, Hindi or Hinglish on Telegram,
  an MCP server so AI agents trade through the same gate, and mandates for Marketplace strategies, whose subscribers
  have no API key.

**No model is in the order path.** Only the Cedar check is inline; models only raise flags that the gate reads. Every
number in an alert or on the dashboard comes from the event log or the state cache.

## What the three demo scenarios show

| Scenario | What happens | Result |
|---|---|---|
| 1 · The crash of 10 Oct 2025 (real Delta BTC prices) | The same short-strangle bot runs twice. Bot A goes straight to the venue; Bot B goes through KAVACH | Drift alarm at 02:20:39 IST, then L1 and L2. L4 at Riya's day-loss cap at 02:41:51, flattened in 12 reduce-only orders. All 31 duplicate hedges of the 02:45 retry storm refused, 372 refusals in all. Bot A is liquidated at 02:50:19 and loses Rs 71,811; Bot B loses Rs 16,478 (the Rs 15,000 cap plus the flatten's slippage). Ten look-alike fleet keys get an early warning |
| 2 · A prompt-injected AI agent | It reads a fake insolvency post, then asks for 25x leverage, a SOL short and close-all | Denied (`LEVERAGE_ABOVE_LANE`), denied (`SYMBOL_NOT_IN_LANE`; the leaked-key pattern freezes the key), held for 2FA. Zero new orders reach Delta |
| 3 · A Marketplace strategy leaves its mandate | A BTC, at-most-3x strategy (learned from 181 trades) goes 20x short on PEPE | `MANDATE_LEVERAGE` and `MANDATE_SYMBOL`: new copies pause within milliseconds and open copies are kept. Subscribers exit, follow with 2FA, or stay paused |

Measured latencies (Cedar alone, KAVACH overhead per decision, and upstream to testnet) are in
[docs/PROGRESS.md](docs/PROGRESS.md). They also appear live in the dashboard's KPI row.

## Run it

You need Python 3.12 with [uv](https://docs.astral.sh/uv/), and Node 20.19 or newer for the dashboard. For the live
part you also need a Delta India **testnet** trading key, whitelisted for your IP. PowerShell:

```powershell
uv sync
Copy-Item .env.example .env              # fill it in; it is gitignored
uv run python -m kavach.tools.check_env  # present or missing for each setting, never a value
uv run uvicorn kavach.server:app --port 8080
```

Without Delta keys the server runs a dry-run venue (`$env:KAVACH_VENUE = "dryrun"` forces it). Start the dashboard in a
second terminal and open http://localhost:5173:

```powershell
cd dashboard
npm install
npm run dev
```

You can start the three scenarios from the dashboard's buttons, or from the command line:
`uv run python -m kavach.sims.scenarios.s1_crash`, `uv run python -m kavach.agent.scripted_agent` (with the server
running), and `uv run python -m kavach.sims.scenarios.s3_marketplace`.

Tests: `uv run pytest -q` (unit), `uv run pytest -m replay` (the full crash replay and the end-to-end test),
`uv run pytest -m testnet` (needs `.env`), `uv run pytest -m bench -s` (Cedar benchmark),
`uv run python -m kavach.tools.latency` (the latency table).

## What is real and what is modelled

- **Real:** the Delta India testnet orders and order ids; the Cedar decisions and their timings; the WebSocket state; the
  Delta heartbeat; the Telegram alerts; the MCP tool calls; Delta's public BTC candles for 10 and 11 October 2025.
- **Modelled:** fills and slippage in the crash replay; option prices (Black-76 with a scripted implied-volatility path);
  the demo trader and her balances; the 50-key fleet; the Marketplace copy engine.

## Rules the code enforces

1. **Testnet only for anything signed.** Signing refuses Delta's production hosts, and a unit test proves it.
   Production is used only for unsigned public market data.
2. **No secrets in git.** Keys live in `.env`. Logs never print a secret or a full signature.
3. **No LLM in the order path.** `kavach/gateway` imports no model, no LLM client and nothing from `kavach/watch`.
4. **Numbers come from the log**, never from model text.
5. **Fail-safe.** When the gate cannot decide, risk-increasing orders are refused and risk-reducing orders pass.

## Repository

| Path | What is there |
|---|---|
| `kavach/gateway/` | The Delta-compatible proxy, the Cedar policies and the decision engine |
| `kavach/delta/`, `kavach/venue/` | The testnet client (signing, REST, WebSocket, rate limiter), and the dry-run and replay venues |
| `kavach/lanes/`, `kavach/marketplace/` | Learning lanes and mandates, owner cards, approval with 2FA |
| `kavach/watch/`, `kavach/actions/`, `kavach/herd/` | Drift watch, ladder, actions (throttle, cancel, flatten, heartbeat), herd radar |
| `kavach/alerts/`, `kavach/agent/` | Alerts (Jinja templates, Telegram) and the MCP server for agents |
| `kavach/sims/` | Bots, the fleet, and scenarios 1 to 3 |
| `dashboard/` | The Vite, React and TypeScript dashboard |
| `docs/` | [Architecture](docs/ARCHITECTURE.md), [Delta API notes](docs/DELTA_API_NOTES.md), [decisions](docs/DECISIONS.md), [research log](docs/RESEARCH_LOG.md), [progress](docs/PROGRESS.md), [demo script](docs/DEMO_SCRIPT.md) |
