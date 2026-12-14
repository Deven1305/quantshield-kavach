# Demo script (6 to 7 minutes)

Finals, Delta Exchange × Techfest (IIT Bombay), 17 Dec 2026. The timings below come from rehearsal runs of the
dashboard on a dry-run server with the laptop on mains power. A narrated recording of the same flow (`KAVACH_demo.mp4`)
is Plan B.

## Before the slot

- Laptop on mains power: on battery the first, unpaced part of the crash replay is about three times slower.
- Server: `uv run uvicorn kavach.server:app --port 8080` (testnet with the keys in `.env`). Dashboard: `cd dashboard`,
  `npm run dev`, http://localhost:5173 at 125% zoom on the 1920×1080 projector, full screen (F11).
- Warm-up: one run of scenario 2. Then restart the server for a clean slate, so every key is Normal and the counters
  are zero. Optionally run the test bot once for a live testnet order id in the feed:
  `uv run python -m kavach.sims.bots.test_bot --base-url http://127.0.0.1:8080`.
- Phone: Telegram open on the KAVACH bot; the authenticator app ready for the owner's code.

## The slot

| Time | Who | Screen | Do | Say (short) |
|---|---|---|---|---|
| 0:00 | Deven | Cover | | "Retail on AlgoHub has the algo, the key and AI agents. It does not have a risk desk. KAVACH is that desk, learned per key, enforced before the book." |
| 0:30 | Deven | Slides 2 and 3 | | Two doors (API key, copy engine); what Delta's controls catch and miss; the five failure modes. Keep it to 60 seconds. |
| 1:30 | Deven | Slide 4 | | Learn, lock, watch, share; the ladder. One sentence each. Stress "no LLM in the order path". |
| 2:15 | Shubham | Dashboard, scenario 1 | Pick **60×**, click **1 Crash replay** | "The crash of 10 October 2025, on Delta's real BTC prices. Riya's short-strangle bot runs twice: Bot A goes straight to the venue, Bot B through KAVACH." The calm hours run at full speed (about 25 s); pacing starts at 02:10 IST. |
| 2:45 | Shubham | Chart, drift panel | Point at the **L1 drift alarm** marker | "02:20: Riya's bot leaves its own forecast band, p under her alpha. KAVACH nudges, then throttles." (about 10 s after pacing starts) |
| 3:05 | Shubham | Timeline | Point at **L4 · Flatten** and **Flatten done** | "02:41: Bot B hits her Rs 15,000 day-loss cap. She opted in to L4: options first, reduce-only slices, the hedge kept until the options are closed. Twelve orders, nothing left open." |
| 3:15 | Shubham | Tiles and feed | Point at **Orders KAVACH refused** and a KAVACH_BLOCKED row | "02:45: the exchange times out on a hedge and the retry bug resends it. Bot A's duplicates go straight through; KAVACH refuses every one of Bot B's." |
| 3:25 | Shubham | Chart | Point at the **liquidated** dot | "Without KAVACH, Bot A is liquidated at 02:50. About Rs 71,800 lost, against Rs 16,500 for Bot B." The replay finishes in the background (about 70 s more at 60×), or press **Stop 1**. |
| 3:45 | Shubham | Owner alerts | Point at the phone, and at the real phone if Telegram is set up | "Every step reached Riya's phone in Hinglish; the L4 message says what KAVACH did and why, every number from the event log." Mention the herd radar line: ten look-alike bots warned, nothing stopped. |
| 4:15 | Dhruv | Scenario 2 | Click **2 AI agent** (about 5 s) | "An AI agent on MCP tools reads a fake insolvency post. 25x leverage: denied. A SOL short: denied, and the key is frozen. Close-all: held for the owner's 2FA. Zero new orders reached Delta." Point at the approval card and the frozen key on the ladder. |
| 5:15 | Dhruv | Scenario 3 | Click **3 Marketplace** (instant) | "The mandate was learned from 181 trades: BTC only, at most 3x. The creator goes 20x short on PEPE: copies pause within milliseconds, open copies stay, each subscriber chooses." |
| 6:00 | Akshat | KPI row, slide 6 | Scroll to the top | Read out the Cedar check p99 and the KAVACH overhead p99. "Only Cedar is inline; models only raise flags." Say what is real and what is modelled. |
| 6:30 | Deven | Slide 8 | | Why Delta wants it: retention, liability (L4 opt-in like a stop-loss), no herd cascades, safe MCP. Close. |

At 30× the paced part takes twice as long: use it only if the scenario 1 slot can stretch to three minutes.

## If something goes wrong

- **"Reconnecting" in the top bar**: the page reopens the stream by itself within a few seconds of the server being back.
- **Short of time in scenario 1**: **Stop 1** ends the replay where it is; the tiles keep the numbers so far.
- **A key is still frozen from a rehearsal**: **Resume (2FA)** on its ladder row, or restart the server.
- **Anything stalls for more than 10 seconds**: switch to `KAVACH_demo.mp4` without apologising at length.

Rules: one person drives the laptop; nobody types secrets on screen; keep the terminal hidden unless asked.
