# Going live: from paper and testnet to real money

Can KAVACH protect real trading? **Yes: it is built the way a production pre-trade gateway is built.** It already
runs on two real environments:

| Mode | Market data | Orders | Keys needed |
|---|---|---|---|
| `KAVACH_VENUE=paper` | **Live** Delta India prices (unsigned public reads) | Filled on a simulated account at the live bid and ask | None |
| `KAVACH_VENUE=testnet` | **Live** Delta India testnet (its marks follow the real index) | **Real** orders on Delta's matching engine, with test funds | Testnet trading key, whitelisted IP |

On real Delta India it **reads** your account with a read-only key (balances, positions, orders, fills) and shows it in
the console; the client refuses anything but GET and the signer refuses any production write, with tests. The one thing
it does not do is sign orders for Delta's production exchange. That is deliberate. Rule 1 of this
project (testnet only for anything signed, proven by a unit test) keeps real money out of a hackathon build. Lifting it
is a reviewed code change with the safeguards below, never a setting someone flips by accident.

## What is already production-grade

- **A drop-in proxy.** KAVACH speaks Delta's own REST API (`/v2/orders`, batch, cancel-all, leverage, close-all, reads).
  A bot changes its base URL and sends one header. Allowed orders reach Delta unchanged, and refused ones get HTTP 403
  `KAVACH_BLOCKED` with machine-readable reasons.
- **A deterministic gate in about a millisecond.** It is a Cedar policy, not a model. Each control is one forbid rule
  with its own reason code, and every decision is logged to DuckDB with its timings.
- **The controls risk teams and regulators ask for:**

| Control | KAVACH reason code | Where the standard comes from |
|---|---|---|
| Max order size (fat finger) | `SIZE_ABOVE_LANE` | FIA best practices; MiFID II RTS 6 art. 15; SEC 15c3-5(c)(1)(ii) |
| Price collar | `PRICE_OUTSIDE_COLLAR` | FIA; MiFID II RTS 6 art. 15; SEC 15c3-5(c)(1)(ii) |
| Order rate / message limits | `PACE_ABOVE_LANE`, `THROTTLED` | MiFID II RTS 6 art. 15; SEBI retail algo framework (10 orders a second) |
| Restricted products | `SYMBOL_NOT_IN_LANE`, `HEDGE_ONLY_PRODUCT` | SEC 15c3-5(c)(2)(ii) |
| Credit or exposure thresholds | `DELTA_ABOVE_LANE`, `DAY_LOSS_CAP` | SEC 15c3-5(c)(1)(i); FIA loss limits |
| Kill switch | `KEY_FROZEN`, "Pause all trading" | MiFID II RTS 6 art. 12; FIA |
| Cancel on disconnect | Delta's dead man's switch (heartbeat) | Exchange practice |
| Real-time monitoring | Drift watch, safety ladder, alerts | MiFID II RTS 6 art. 16 |
| Fail-safe automated rejection | `CHECK_ERROR_FAIL_SAFE` | MiFID II RTS 6 art. 15 |

- **Live risk state.** On testnet, positions, orders and fills come from Delta's private WebSocket and prices from the
  public one. Stale data refuses new risk after a few seconds, while exits always pass.
- **A human in the loop where it matters.** Close-all, resuming a restricted key and approving a new lane all need the
  owner's TOTP code. Alerts go out on Telegram in English, Hindi or Hinglish.
- **Cancel on disconnect.** KAVACH keeps Delta's heartbeat alive. If KAVACH (or its watcher) stops, Delta cancels the
  open orders itself.

## What going live needs

1. **A production key.** On a Delta India account, create an API key with Trading permission. Delta allows only Indian
   IP addresses to be whitelisted, for trading and read-only keys alike. Keep a separate read-only key for anything
   that only reads.
2. **A host with a static Indian IP.** Use a small cloud VM in an Indian region (for example Mumbai or Hyderabad) with
   a static IP whitelisted on the key. Delta's servers are in AWS Tokyo, so plan for tens of milliseconds to the
   exchange; KAVACH adds about one.
3. **A reviewed change that lifts rule 1, on purpose.** Production gets its own allowlist entry and an explicit
   two-part opt-in (for example `DELTA_ENV=production` plus a `KAVACH_LIVE_TRADING` acknowledgement). Tests prove
   production is refused unless both are set. The signer's host check stays; it simply gains one allowed host.
4. **Shadow mode first.** For a week or two, KAVACH should log what it would have refused while forwarding everything.
   That shows whether each learned lane fits real flow before it blocks anything. (Not built yet; it is a small switch
   in the gateway.)
5. **Then enforce, small.** Start with tight lanes and tiny sizes. Rehearse the kill switch: Pause all trading, check
   that orders are cancelled, then resume with 2FA. Rehearse the heartbeat: stop KAVACH and check that Delta cancels the
   resting orders.
6. **Real security around it.** Today the dashboard's dev proxy adds the admin token on the server side, which is safe
   on one laptop. A shared deployment needs:
   - HTTPS and a real login (OIDC or SSO) in front of the console;
   - secrets in a secret manager rather than `.env`;
   - key rotation, and one Delta key per bot so a leak is contained;
   - backups of the DuckDB decision log (it is the audit trail).
7. **Operations.** Run it as a service that restarts itself, monitor its health route and the heartbeat, and alert if
   live prices go stale.
8. **Hardening we would add for real money.**
   - A per-order notional cap in rupees, next to the size cap.
   - A duplicate-order check: the same order repeated within seconds without a `client_order_id` is the retry bug
     behind scenario 1.
   - Account-wide limits across all keys.
   - Periodic reconciliation of KAVACH's positions against Delta's.
   - A price sanity check against the index price.
   - A tighter risk-reducing exception. Today an order that shrinks the position *or* the key's absolute net delta
     passes every lane limit, so an exit is never blocked. It also lets a key that is short BTC buy a perpetual outside
     its lane, because that cuts its net delta. For real money, limit the exception to the lane's own markets and to
     orders that shrink a position.

## Legal and compliance (not legal advice)

- Delta Exchange India is a virtual digital asset (VDA) platform registered with FIU-IND. Crypto derivatives in India
  do not have a SEBI-style algo-trading regime. SEBI's retail algo framework (in force from 1 April 2026) covers stock
  brokers and exchanges, not crypto. Its ideas map cleanly onto KAVACH anyway:
  - its unique algo ID is KAVACH's per-key identity;
  - its registered static IP is KAVACH's fixed host;
  - its 10-orders-a-second threshold is KAVACH's per-key pace limit.
- A trader running KAVACH on their own machine for their own account is using a tool. **Offering KAVACH as a hosted
  service that holds other people's API keys** is different: it brings security and data-protection duties (India's
  DPDP Act) and possibly registration questions. Take legal advice before doing that.

## Where KAVACH stands at the finals

- **Paper mode** shows the whole product on live Delta India prices from any network, with no keys.
- **Testnet mode** shows real order ids from Delta's matching engine. It needs the team's testnet key, used from a
  whitelisted IP.
- **Production signing stays off.** Turning it on is the reviewed change described above.

## Sources

- FIA, *Best Practices for Automated Trading Risk Controls and System Safeguards* (July 2024):
  https://fia.org/sites/default/files/2024-07/FIA_WP_AUTOMATED%20TRADING%20RISK%20CONTROLS_FINAL_0.pdf
- MiFID II RTS 6, Commission Delegated Regulation (EU) 2017/589, art. 12 (kill functionality), art. 15 (pre-trade
  controls) and art. 16 (real-time monitoring):
  https://www.legislation.gov.uk/eur/2017/589/article/15/data.html
- SEC market access rule 15c3-5 and the first enforcement case under it (Knight Capital, 2013):
  https://www.sec.gov/news/press-release/2013-222
- Chicago Fed Letter 303 on the Knight Capital incident:
  https://www.chicagofed.org/publications/chicago-fed-letter/2012/october-303
- SEBI's retail algo framework as brokers implement it (from 1 April 2026):
  https://support.fyers.in/portal/en/kb/articles/what-are-the-new-sebi-rules-for-retail-algo-trading-from-april-01-2026
  and https://zerodha.com/z-connect/business-updates/explaining-the-latest-sebi-algo-trading-regulations
- Delta Exchange India API documentation (keys, IP whitelisting, heartbeat, price band): https://docs.delta.exchange/
- FIU-IND registration of VDA service providers (overview):
  https://cms.law/en/int/expert-guides/cms-expert-guide-to-crypto-regulation/india
