# KAVACH: pre-trade safety for automated trading on Delta Exchange India

**KAVACH stops a runaway bot before the exchange sees its order.** It sits between trading bots and Delta. Every order
is checked in about a millisecond against limits learned from how that bot normally trades. Out-of-line orders are
refused with a plain reason and a safer order the trader can send instead. A hedge is offered when exposure runs high,
and a key is paused when its behaviour turns.

Team QuantShield (Deven Mahajan, Shubham Chavan, Akshat Kumar, Dhruv Kothari) · Delta Exchange × Techfest 2026.

## Try it

Open **https://kavach.tail51db02.ts.net** (served from our laptop while judging runs), then **Check an order**
(the first page):
1. **What the trader does.** Pick a bot's key, a perpetual or any live BTC option, a side, a size and a price.
2. **Change the situation.** Set a position, a loss so far today, or a market move from −25% to +25%. Or use your real
   Delta position.
3. **What KAVACH sees.** Delta's live quote, the order-book depth for this size, the key's net delta and day P&L, and
   the drift model.
4. **The decision, and why.** Every check with its numbers, plus market warnings: a wide spread, a thin book, a fast
   market, an option off its smile.
5. **The action.** Send the order, place the **safer order** (resized or repriced, and re-checked by the gate), or
   **hedge now**.

Every input change re-runs the real check. Nothing is scripted. The presets (fat finger, price typo, near the cap,
crash) only fill in inputs.

Also try:
- **Bots & keys → Start desk.** A bot trades live prices through KAVACH; its buttons make five classic bot mistakes,
  and 2FA resumes a paused key.
- **Impact for Delta.** What KAVACH measured, and the crash backtest.
- **Crash replays.** 10 October 2025 on Delta's real prices.

## What is real

| Real | Modelled |
|---|---|
| Delta India's live prices, order books and option chain (public API) | Fills in paper mode, if no testnet key is set |
| Orders placed, cancelled and refused on **Delta's testnet** with our API key (real order ids, test money) | Option prices inside the crash backtest (Black-76 on the real BTC price) |
| Your real Delta India account, **read-only**: balances, positions, orders, fills | The AI-agent and Marketplace incidents |
| Delta's real BTC candles for the 10 Oct 2025 crash backtest | |

KAVACH never places a real-money order. Orders are signed only for Delta's testnet; on real Delta India it only reads,
with a read-only key (enforced in code and covered by tests).

## Run it (Windows PowerShell)

You need Python 3.12 with [uv](https://docs.astral.sh/uv/) and Node 20.19 or newer.
```powershell
uv sync
uv run python -m kavach.tools.setup_env    # creates .env and fills the admin token, bot tokens and 2FA secret
uv run python -m kavach.tools.owner_2fa    # shows the owner's 2FA as a QR code for your authenticator app
```
Paste your Delta keys into `.env`, then check (it prints present or missing, never a value):
```powershell
uv run python -m kavach.tools.check_env
uv run uvicorn kavach.server:app --port 8080
```
In a second terminal, `cd dashboard; npm install; npm run dev` and open http://localhost:5173. For the public link,
one command serves everything from this laptop and opens a tunnel: `uv run python -m kavach.tools.serve`
(see [docs/HOSTING.md](docs/HOSTING.md)).

| Key in `.env` | Where it comes from | Needed for |
|---|---|---|
| `DELTA_API_KEY`, `DELTA_API_SECRET` | demo.delta.exchange → API Keys (Trading, your IP whitelisted) | real testnet orders (`KAVACH_VENUE=testnet`) |
| `DELTA_READ_API_KEY`, `DELTA_READ_API_SECRET` | delta.exchange → API Keys (**Read Data only**, IP whitelisted) | your real account in the console (optional) |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | @BotFather on Telegram, then `kavach.tools.telegram_setup` fills the chat id | alerts on your phone (optional) |
| everything else | `setup_env` fills it | |

With no Delta key at all, `KAVACH_VENUE=paper` trades a simulated account on Delta India's live prices. `uv run python -m kavach.tools.check_keys` checks every key against Delta and Telegram; the two optional ones are explained in [docs/OPTIONAL_SETUP.md](docs/OPTIONAL_SETUP.md).

## How it works

The bot changes one URL and sends one `kavach-key` header: KAVACH speaks Delta's own REST API.
- **The gate:** a deterministic [Cedar](https://www.cedarpolicy.com/) policy, with one rule per reason code. No model is
  in the order path.
- **The checks:** order size, a 2% price collar, order rate, leverage, allowed markets, net delta after the order
  (option greeks included), day-loss cap, trading hours, and the key's safety level.
- **Fail-safe:** stale data refuses new risk, while exits always pass.
- **Learned limits:** each key's lane is learned from its own orders and approved by the owner with 2FA.
- **Beside the stream:** a drift watch (a time-series forecast plus conformal p-values) and a safety ladder (nudge,
  throttle, risk-reducing only, flatten, freeze), with alerts on Telegram.
- **Exchange-side backstop:** Delta's dead man's switch cancels open orders if KAVACH stops.

## Why Delta wants it

In the backtest of 10 October 2025 (the same short-strangle bot on Delta's real BTC prices):
- **Without KAVACH:** it is liquidated at 02:50 IST and loses **Rs 71,811**.
- **With KAVACH:** it stops at its owner's cap and loses **Rs 16,478**.
- **The retry storm:** KAVACH refuses all 31 of its duplicate hedges.

A trader who keeps their account keeps trading, which means retention and volume for Delta. Normal orders pass in
about a millisecond, so nothing slows down. KAVACH needs no heavy infrastructure: one process on Delta's own APIs, with
no paid model or external service. It could run in Delta's API gateway, as an AlgoHub setting, or beside a trader's
bot. The **Impact for Delta** page works this through with your own assumptions.

## More

[User guide](docs/USER_GUIDE.md) · [Full overview](docs/OVERVIEW.md) · [Architecture](docs/ARCHITECTURE.md) · [Hosting](docs/HOSTING.md) ·
[Going live](docs/GOING_LIVE.md) · [Demo script](docs/DEMO_SCRIPT.md) · [Delta API notes](docs/DELTA_API_NOTES.md) ·
[Decisions](docs/DECISIONS.md) · [Progress](docs/PROGRESS.md).

Tests: `uv run pytest -q` (560 tests); the replay end to end: `uv run pytest -m replay`.
