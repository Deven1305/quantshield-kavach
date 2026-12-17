# Using KAVACH: a guide to the app

This guide explains what KAVACH is, what every part of the console does, and how to use it, step by step. To run
it, see the [README](../README.md); for how the parts fit together, see [ARCHITECTURE.md](ARCHITECTURE.md).

## 1. What KAVACH is

KAVACH is a safety layer for automated trading on Delta Exchange India. A trader's bot (or an AI agent, or a copied
strategy) sends its orders to KAVACH instead of straight to Delta: it changes one URL and adds one header. For every
order, KAVACH:
1. checks it in about a millisecond, before Delta sees it, against limits learned from how this bot normally trades
   and against the live market;
2. passes it to Delta unchanged when it is normal;
3. refuses it when it is not, with a plain reason, and offers a safer order the trader can send instead;
4. offers a hedge when the bot's exposure runs high.

Beside the order stream, KAVACH watches each bot's behaviour. When a bot starts acting unlike itself (a loop, a crash
night, a leaked key), KAVACH steps down what it may do. Only the owner, with a 2FA code, can give that back.

**The idea in one picture: the bank OTP.** Your bank knows how you usually spend. If your card suddenly pays ₹2 lakh
at 3 a.m., the bank stops it and asks for an OTP. KAVACH does the same for trading bots, and it never traps anyone in
a trade: orders that only reduce risk always pass.

```
your bot ──(base URL changed to KAVACH)──> KAVACH ──(allowed orders, unchanged)──> Delta Exchange India
                                             │
                                             └── refused: HTTP 403 with the reasons; the console shows a safer order
```

## 2. The parts, in plain words

| Part | What it does |
|---|---|
| **The gate** | Runs every check on every order. The rules are written in Cedar, a policy language Amazon built: one rule per check, the same answer for the same input, in about a millisecond. No AI model is involved in this step |
| **Lanes** | Each key's normal behaviour: its usual order sizes, pace, markets, leverage, hours and exposure. Learned from the key's own history and approved by the owner with 2FA |
| **Live state** | Each key's positions, net delta (its exposure, in BTC) and today's profit or loss, kept up to date from Delta |
| **Drift watch** | A small forecasting model plus a statistical test. It notices when a key's behaviour stops looking like itself, beside the order stream so it never slows an order down |
| **Safety ladder** | How much freedom a key has: normal, then a nudge (L1), then slowed down (L2), then risk-reducing orders only (L3), then closing out (L4, only if the owner opted in), then frozen. Going back up needs the owner's 2FA |
| **Alerts** | In the console, in English, Hindi or Hinglish. Every number in an alert comes from the event log |
| **Dead man's switch** | On testnet, KAVACH keeps Delta's heartbeat alive. If KAVACH ever stops, Delta itself cancels the open orders |

## 3. Where the data comes from

| Mode (`KAVACH_VENUE`) | Prices | Orders | Keys needed |
|---|---|---|---|
| `testnet` | Delta's live testnet market | **Real orders on Delta's testnet**, with real order IDs and test funds | A testnet trading key |
| `paper` | **Delta India's live prices** | Filled on a simulated account at the live best bid and ask | None |
| Crash replays (any mode) | Delta's real BTC candles of 10 Oct 2025 (option prices modelled) | Inside the server only; nothing reaches an exchange | None |

The sidebar shows the mode under "Environment".

## 4. The checks, and what each refusal means

| Check | Shown as | What it means |
|---|---|---|
| Max order size | Order too large | Bigger than the largest order this key normally sends |
| Price collar | Price too far through the market | A buy priced above the market, or a sell below it, by more than 2%: usually a typo'd price |
| Order rate | Too many orders a minute | Faster than the key's normal pace: a loop or a retry storm |
| Leverage cap | Leverage above the lane | More leverage than this key uses |
| Allowed markets | Market outside the lane | A market this key never trades; a leaked key often shows up this way |
| Allowed markets | Perpetual only to hedge | This key may use perpetuals only to reduce its options exposure |
| Order types | Order type not allowed | For example a market order from a key that only sends limit orders |
| Trading hours | Outside trading hours | The key is trading at an hour it never does |
| Net exposure cap | Net exposure above the cap | After this order, the key's net delta would pass its cap |
| Day-loss cap | Day-loss cap reached | The key has lost its daily limit; only orders that cut risk go through |
| Safety ladder | Throttled / Key restricted to reducing risk | The key is on L2 (paced) or L3/L4 (only risk-reducing orders) |
| Kill switch | Key frozen | Frozen by the owner, or as a leaked key, until the owner resumes it with 2FA |
| Close-all needs 2FA | Close-all waits for 2FA | Closing every position is held until the owner approves it |
| Key identity | Unknown key | The token does not belong to an approved key |
| Fail-safe | Refused to stay safe | KAVACH could not judge the risk (stale prices or an error), so it refused new risk; exits still pass |

## 5. The console, page by page

Along the top: Delta India's live prices for BTC, ETH, SOL and XRP, the time in IST, and **New order** (the order
ticket). In the sidebar: the mode, your Delta account's status, and **Pause all trading** (freezes every key at once).

### Trade safely

**Check an order** is the main page, and the one to start with. It is the trader's whole journey on one screen, in
five numbered steps:
1. **What the trader does:** pick the key (which bot), the market (a perpetual, or any live BTC option), buy or sell,
   the size, the order type and the price. Presets fill these in: *Normal order*, *Fat finger*, *Price typo*,
   *Near the cap*, *Crash: BTC −10%*.
2. **Change the situation (what-if):** the key's position in that market, its loss so far today, and a market move
   from −25% to +25%. **Back to the live state** clears the what-ifs. What-ifs never change the real state.
3. **What KAVACH sees:** Delta's live quote (bid, ask, spread, how fast it moved in the last minute), the order book
   for this size (how much fills now and at what average price), and the key's net delta and day P&L.
4. **The decision, and why:** a green light or a refusal, then every check with its numbers: pass, fail, "waived:
   reduces risk", or not applicable. Below it, market warnings: a wide spread, a thin book, a fast market, an option
   priced off its volatility smile, or an option about to expire.
5. **The action:**
   - **Send** sends the order exactly as set, through the same gate as a bot's order;
   - **Place it** sends the **safer order** KAVACH suggests (smaller, repriced to the live price, a limit instead of
     a market order, or a reduce-only exit), which the gate has already checked;
   - **Hedge now** appears when the key's exposure is near its cap and sends a perpetual that brings it back down.

Every change re-runs the real check on the server. Nothing is sent until you press a button.

**Overview** is everything KAVACH is protecting, live: the order flow as it happens, the market, each key's safety
level and how close it is to its limits, why orders were refused, the latest alerts and the gate's speed.

### Monitor

- **Order activity:** every order any bot sent, and what KAVACH decided. Filter by outcome (allowed, blocked, held)
  or by key, and click a row for the full explanation, with the numbers behind each check.
- **Portfolio:** the account KAVACH trades on (paper or testnet): balance, unrealized and realized P&L, margin, what
  is available, equity during this session, open positions, open orders (with Cancel), and fills.
- **Markets:** Delta's perpetual futures with live prices. **Order** opens the ticket for that market.

### Protect

- **Bots & keys:**
  - each key's safety level and how far it is from its limits, with **Freeze** for each key;
  - the **Sample desk**, a small bot that trades live prices through KAVACH. **Start desk** runs it, and its buttons
    make the five mistakes real bots make: *Fat-finger size*, *Price typo*, *Wrong market*, *Leverage jump* and
    *Retry loop*;
  - **Connect a bot**: a Python and a curl example for pointing your own bot at KAVACH.
- **Guardrails:** every pre-trade control, with each key's limits from its approved lane, and the reason codes in
  plain words.
- **Alerts & approvals:** actions waiting for the owner's 2FA code (resuming a key, approving a close-all or a new
  lane), the alert history with the numbers behind each alert, and where alerts go.

### For Delta

**Impact for Delta:**
- what this prototype measured live: orders checked and refused, and the exposure it refused, priced at Delta's live
  marks;
- the crash backtest of 10 Oct 2025;
- a projection of what KAVACH would mean for Delta, with assumptions you can change;
- how Delta could ship it, with no heavy infrastructure.

### Lab

**Crash replays** runs three real-world incidents inside the server, against the same gate, ladder and alerts as live
trading. Nothing reaches an exchange:
1. **The 10 Oct 2025 crash:** the same options-selling bot on Delta's real BTC prices, with and without KAVACH;
2. **A poisoned AI agent:** an agent reads a fake news story and tries to trade on it. KAVACH refuses the 25x leverage
   and the short in a coin the agent never traded, freezes the agent's key as a leaked key, and holds close-all for the
   owner's 2FA. The key stays frozen until the owner resumes it or presses Reset demo;
3. **A Marketplace strategy breaks its mandate:** a copied strategy tries to trade outside what its subscribers
   signed up for.

Choose the replay speed; **Stop replay** ends it.

### System

**System health** shows:
- where allowed orders go;
- the prices the gate uses, and whether the gate's own data is fresh. On testnet the gate follows its own feed from
  Delta. If that feed stops (for example because Delta refuses the machine's IP), new risk is refused and the feed
  restarts by itself every few seconds to a minute; the row says why it stopped and when it tries again;
- the gate's latency (median and 99th percentile);
- Delta's rate limit;
- the dead man's switch.

**The drift model.** The drift watch panel on Guardrails shows which model draws each key's forecast band:
- **Model: Toto 2** is Datadog's time-series model;
- **Model: EWMA fallback** is shown while Toto restarts after a stall. The server tries Toto again every minute, and
  the hover text says why it fell back.

**Owner mode (on the public link).**
- The link is shared by every visitor. So freezing or resuming a key, editing or approving lanes, changing a drift
  budget, approving held actions and Reset demo need the team's PIN. Owner mode, at the bottom left, asks for it.
- **Reset demo** also asks for the 2FA code. It stops the sample desk and the replay, cancels resting orders, puts every
  key back to Normal and restarts the drift watch.
- Everyone can check, place and cancel orders and run the desk and the replays, within per-minute limits that all
  visitors share.

## 6. How to use it: six journeys

### A. Check an order (the judge's journey, two minutes)

1. Open the link and click **Check an order, live**.
2. Press **Normal order**. Expect a green light, with every check passing and its numbers.
3. Press **Price typo**. Expect a refusal, "Price too far through the market". The safer order is the same order at
   the best live price: press **Place it**, and it is accepted with an order ID.
4. Press **Near the cap**. Expect "resize": a smaller order that fits, and **Hedge now**, which brings exposure back
   down.
5. Drag the market move to −10% (or press **Crash: BTC −10%**) and watch the answer change.
6. Pick a BTC option instead of BTCUSD. Options add their own warnings, such as an option priced off its smile, or one
   about to expire.

### B. Watch a bot make mistakes and get stopped

1. Go to **Bots & keys** and press **Start desk**. The sample bot starts trading live prices.
2. Press **Fat-finger size**. The order is refused, and the key steps down the safety ladder.
3. Open **Order activity** to see the refusal and why; open **Alerts & approvals** to see the alert.
4. The desk waits while its key is restricted. To give the key its freedom back, press **Resume** on Bots & keys
   and enter the 6-digit code from your authenticator app. (Add KAVACH to the app once with
   `uv run python -m kavach.tools.owner_2fa`: it shows a QR code to scan and checks one code.)

### C. Send an order yourself

Press **New order** (top right), choose the key, the market, the side, the size and the price, and send. It goes
through the gate like any bot's order; refused orders come back with the reasons.

### D. Replay the crash

Open **Crash replays**, press **1 · The 10 Oct 2025 crash**, and pick a speed. Watch the drift alarm, the ladder
stepping down, the close-out at the owner's day-loss cap, and the 31 duplicate hedges refused. At the end, compare
the bot without KAVACH (liquidated, ₹71,811 lost) with the one through KAVACH (₹16,478 lost).

### E. Show the value for Delta

Open **Impact for Delta**. The top numbers are measured live by this server: orders checked, refused, the exposure
refused and the cost per order. The backtest is the crash replay. Change the assumptions (traders running bots, how
many have a bot incident a month, how many leave after a blow-up) to see the projection move.

### F. Connect your own bot

Point the bot at KAVACH's address instead of Delta's and add the header `kavach-key: <the bot's token>` (the tokens
are in `KAVACH_CLIENT_KEYS` in `.env`). KAVACH speaks Delta's own REST API (`/v2/orders` and the rest), so nothing else
changes. **Bots & keys → Connect a bot** has a ready-made Python and curl example.

## 7. Words used in the app

| Word | Meaning |
|---|---|
| Key | One bot, agent or strategy, identified by its token |
| Lane | A key's normal behaviour, which its limits come from |
| Net delta | A key's overall exposure to the price, in BTC: positive gains when the price rises, negative when it falls |
| Collar | How far through the market a limit price may be (2% by default) |
| Reduce-only | An order that can only shrink a position, never open a new one |
| Hedge | An order that cuts exposure, such as selling a perpetual against a long position |
| Testnet | Delta's test exchange: the same API and order format, with test funds |
| Paper | A simulated account, filled on Delta India's live prices |
| 2FA / TOTP | The 6-digit code from an authenticator app; the owner's approval for resumes, close-alls and new lanes |
