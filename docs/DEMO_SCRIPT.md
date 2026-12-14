# Demo script (7 minutes)

Finals, Delta Exchange × Techfest (IIT Bombay), 17 Dec 2026. The demo has two halves:
- **live**: the console on Delta India's real-time prices, with a bot trading through KAVACH and making real mistakes;
- **replayed**: three real incidents, replayed against the same gate.

A narrated recording of the same flow (`KAVACH_demo.mp4`) is Plan B.

## Before the slot

- Laptop on mains power: on battery the crash replay's first, unpaced part runs about three times slower.
- `.env` has `KAVACH_ADMIN_TOKEN`, `TOTP_SECRET` (the same secret is in the authenticator app) and, for the phone,
  `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.
- Server, choosing the mode on the day:
  - **Testnet**: if the venue's IP is whitelisted on the testnet key, use `$env:KAVACH_VENUE = "testnet"`. Orders get
    real Delta order ids.
  - **Paper**: otherwise, or if testnet misbehaves, use `$env:KAVACH_VENUE = "paper"`. It needs internet but no keys.
  - Then run `uv run uvicorn kavach.server:app --port 8080`.
- Dashboard: `cd dashboard`, `npm run dev`, http://localhost:5173. On the 1920×1080 projector use 110% zoom and full
  screen (F11). Open the landing page (`#/`) and leave the console's Overview in a second tab.
- Warm-up: start the sample desk once, send one mistake, resume with 2FA, stop the desk. Then restart the server for a
  clean slate (every key Normal, counters at zero).
- Phone: Telegram open on the KAVACH bot, and the authenticator app ready.

## The slot

| Time | Who | Screen | Do | Say (short) |
|---|---|---|---|---|
| 0:00 | Deven | Landing page | Point at the live panel (BTC price from Delta) | "Retail traders on Delta now have bots, API keys and AI agents. They do not have a risk desk. KAVACH is that desk: one hop between the bot and the exchange." |
| 0:30 | Deven | Landing, How it works | Scroll once | "The bot changes one URL and one header. Every order is checked in about a millisecond by a deterministic policy, not a model, against limits learned from how that bot normally trades." |
| 1:00 | Shubham | Console, Overview | Click **Open console**, then **Bots & keys → Start desk** | "This desk trades BTC and ETH on Delta's live prices right now" (paper) or "on Delta testnet: those are real order ids" (testnet). Go back to the Overview: the order flow and the market ticking. |
| 1:40 | Shubham | Bots & keys | Click **Price typo** | "A limit 3% through the market. Delta's own band is 5%, so Delta would take it. KAVACH's 2% collar refuses it, and the bot keeps trading." |
| 2:00 | Shubham | Bots & keys, then phone | Click **Fat-finger size** | "Ten times its normal size: refused. A hard limit, so the safety ladder holds the key to risk-reducing orders only, the desk pauses, and the owner's phone gets the alert." Show the phone. |
| 2:30 | Shubham | Bots & keys | **Resume** on the fleet card, type the code | "Only the owner's 2FA code brings it back." The desk resumes. |
| 2:45 | Shubham | Order activity | Click the blocked row | "Every refusal explained in plain words, with the numbers the gate used: the limit, the price, the latency." |
| 3:05 | Dhruv | Crash replays | Pick **60×**, click **1 · The 10 Oct 2025 crash** | "The crash of 10 October 2025 on Delta's real BTC prices. The same short-strangle bot runs twice: Bot A goes straight to the venue, Bot B through KAVACH." |
| 3:35 | Dhruv | Chart | Point at **L1 drift alarm**, then **L4 · Flatten** | "02:20: the bot leaves its forecast band; KAVACH nudges, then throttles. 02:41: the day-loss cap; it opted in to L4, so KAVACH flattens it in reduce-only slices." |
| 4:05 | Dhruv | Chart, tiles | Point at the **liquidated** dot and **Orders KAVACH refused** | "At 02:45 the retry bug resends hedges: Bot A's duplicates go through, every one of Bot B's is refused. Bot A is liquidated at 02:50 and loses about Rs 71,800; Bot B about Rs 16,500." Press **Stop replay** if short of time. |
| 4:45 | Dhruv | Crash replays | Click **2 · A poisoned AI agent** | "An AI agent reads a fake insolvency post. 25x leverage: denied. A SOL short: denied, and the key is frozen. Close-all: held for 2FA. Zero new orders reached Delta." |
| 5:25 | Dhruv | Crash replays | Click **3 · A Marketplace strategy** | "The mandate was learned from 181 trades: BTC only, at most 3x. The creator goes 20x short on PEPE: copies pause in milliseconds, and each subscriber chooses." |
| 5:55 | Akshat | Guardrails, then System health | Scroll the controls table | "These are the pre-trade controls the FIA, MiFID II and the SEC market access rule describe, with limits per key. Gate latency p99 is on System health. No model in the order path; every number from the event log." |
| 6:30 | Deven | Slide 8 (or the landing page) | | "Real money: the design is production-grade. What it takes is a static Indian IP, a production key and a deliberate, reviewed switch; we kept it testnet-only for the competition." Why Delta wants it: retention, no herd cascades, safe AI agents. Close. |

At 30× the paced part of scenario 1 takes twice as long: use it only if that slot can stretch to three minutes.

## If something goes wrong

- **"Reconnecting" in the sidebar**: the page reopens the stream by itself within a few seconds of the server being
  back.
- **Live prices "Delayed" or "Offline"**: the venue's internet is down or Delta is slow. New risk is refused
  automatically (the fail-safe; say so). The crash replays need no internet.
- **Testnet answers `ip_not_whitelisted_for_api_key`**: restart the server with `$env:KAVACH_VENUE = "paper"`.
- **A key is still restricted from a rehearsal**: **Resume** with the 2FA code on Bots & keys, or restart the server.
- **The dashboard shows a blank page after a `git pull`**: stop `npm run dev` and start it again.
- **Anything stalls for more than 10 seconds**: switch to `KAVACH_demo.mp4` without apologising at length.

Rules: one person drives the laptop; nobody types secrets on screen; keep the terminal hidden unless asked.
