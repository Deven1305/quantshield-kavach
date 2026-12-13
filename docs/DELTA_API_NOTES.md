# Delta Exchange India API: verified notes for KAVACH

Researched from docs.delta.exchange, the delta-exchange-mcp README and Delta's help centre between 24 Nov and 12 Dec 2026.
Treat every line as "true when written". Before you code against a line marked **(verify)**, open the docs and check it.
If the docs disagree with this file, the docs win: fix this file in the same commit.

Primary sources
- API docs: https://docs.delta.exchange/
- Official Python client: https://github.com/delta-exchange/python-rest-client (PyPI: `delta-rest-client`)
- Official MCP server: https://github.com/delta-exchange/delta-exchange-mcp
- Algo Marketplace help page: https://www.delta.exchange/support/solutions/articles/80001185498-how-algo-marketplace-works-on-delta-exchange

## 1. Environments (India only)

| Use | REST base URL | Private WebSocket | Public WebSocket |
|---|---|---|---|
| Testnet (ALL our trading) | `https://cdn-ind.testnet.deltaex.org` | `wss://socket-ind.testnet.deltaex.org` | `wss://socket-ind-pub.testnet.deltaex.org` |
| Production (public GET market data ONLY, never with keys) | `https://api.india.delta.exchange` | `wss://socket.india.delta.exchange` | `wss://public-socket.india.delta.exchange` |

- Testnet website: testnet.delta.exchange (also reachable as demo.delta.exchange). Testnet keys work only on testnet; production keys only on production.
- Delta Global (`api.delta.exchange`) is a different exchange. Do not use it.
- Delta's servers run in AWS Tokyo, so expect tens of milliseconds of network latency from India.
- All REST paths start with `/v2` (for example `/v2/products`, `/v2/orders`, `/v2/history/candles`).

## 2. Authentication (REST)

Headers on every signed request:
- `api-key`: the key
- `timestamp`: Unix time in **seconds**, as a string **(verify: seconds, not ms)**
- `signature`: hex HMAC-SHA256 with the API secret
- `User-Agent`: required. Requests without it are rejected. Use something like `kavach/0.1`.
- `Content-Type: application/json` for bodies

Signature payload = `method + timestamp + requestPath + queryString + body`
- `method` upper case: `GET`, `POST`, `PUT`, `DELETE`
- `requestPath` includes `/v2/...`
- `queryString` includes the leading `?` when present, empty string otherwise
- `body` is the exact JSON string you send (serialize once, sign that string, send that same string)
- The signature is valid for about **5 seconds**: keep the machine clock synced (NTP). "Signature expired" means clock drift or slow code between signing and sending.

Keys
- Two permission types: Read Data and Trading.
- **Trading keys require whitelisted IPs.** Errors: `ip_blocked`, `ip_not_whitelisted_for_api_key`. Read-only keys are limited to Indian IPs.
- Practical consequence: the KAVACH proxy must call Delta from a fixed public IP (a cloud VM in an Indian region with a static IP), or you must re-whitelist the venue IP on the day.

## 3. Rate limits

- 20,000 weight per fixed 5-minute window per user. Over the limit: HTTP 429 with header `X-RATE-LIMIT-RESET` (time until the window resets).
- Weights: 3 for products, orderbook, tickers, open orders, positions, balances, candles. 5 for place, edit or delete order. 10 for order history and fills. 25 for batch order calls.
- So about 4,000 single order placements per 5 minutes.
- Matching engine: 500 operations per second per product. Cancels are not rate-limited.
- KAVACH must read state from the private WebSocket, not by polling REST, so it never spends the user's quota.

## 4. Orders

Place: `POST /v2/orders`. Body fields:
- `product_id` (int) or `product_symbol` (string, e.g. `BTCUSD`)
- `size` (**integer contracts**). BTCUSD perpetual: 1 contract = 0.001 BTC, tick size 0.5, product_id 27 on production. Testnet IDs differ: look them up with `GET /v2/products`.
- `side`: `buy` or `sell`
- `order_type`: `limit_order` or `market_order`
- `limit_price` (string)
- `time_in_force`: `gtc` or `ioc` **(verify whether `fok` exists)**
- `post_only` (bool), `reduce_only` (bool)
- `client_order_id` (string; use it for idempotent retries) **(verify max length)**
- stop fields: `stop_order_type`, `stop_price`, `trail_amount`, `stop_trigger_method`
- bracket fields: `bracket_*` (attach take-profit and stop-loss legs)
- `mmp`: `disabled` or `mmp1` to `mmp5`
- `cancel_orders_accepted`

Other order endpoints
- Edit: `PUT /v2/orders`
- Cancel: `DELETE /v2/orders` with `{id, client_order_id, product_id}`
- Cancel all: `DELETE /v2/orders/all` with `product_id` or `contract_types`, plus flags `cancel_limit_orders`, `cancel_stop_orders`, `cancel_reduce_only_orders` **(verify exact flag names)**
- Batch: `POST`, `PUT`, `DELETE /v2/orders/batch`: at most 50 orders, limit orders only, no `ioc`
- Open orders: `GET /v2/orders`

## 5. Positions and leverage

- `GET /v2/positions/margined`: all margined positions, may lag up to about 10 s
- `GET /v2/positions`: real time, for one product or underlying **(verify required params)**
- `POST /v2/positions/close_all` with `{close_all_portfolio, close_all_isolated, user_id}`: closes **everything** on the account. KAVACH treats it as the most dangerous call.
- Set leverage: `POST /v2/products/{product_id}/orders/leverage` with `{leverage}`

## 6. Dead Man's Switch (heartbeat)

- Create: `POST /v2/heartbeat/create` with `{heartbeat_id, impact, contract_types, underlying_assets, product_symbols, default_ttl, config: [{action: "cancel_orders" | "spreads", unhealthy_count, value}]}`
- Acknowledge (keep alive): `POST /v2/heartbeat` with `{heartbeat_id, ttl}`
- Read: `GET /v2/heartbeat`
- When acknowledgements stop, Delta **cancels open orders** in scope. It never closes positions.
- There is no endpoint called "cancel-after". Do not use that name anywhere.
- KAVACH uses this as its own fail-safe: the watcher keeps a heartbeat alive; if the watcher dies, Delta cancels the open orders.

## 7. Market Maker Protection (MMP)

- `PUT /v2/users/update_mmp` with `{asset, window_interval, freeze_interval, trade_limit, delta_limit, vega_limit, mmp}`; reset with `PUT /v2/users/reset_mmp`.
- Available to registered market makers by default. Limits are per underlying asset and set by hand.
- Private channel `mmp_trigger` reports triggers.
- KAVACH's difference: limits are learned per key, cover every client type and every product, and also cover Marketplace strategies.

## 8. Market data

- Products: `GET /v2/products` (filter by `contract_types`, e.g. `perpetual_futures`, `call_options`, `put_options`) **(verify filter names)**
- Tickers: `GET /v2/tickers`, `GET /v2/tickers/{symbol}`. Option tickers carry greeks **(verify field names)**.
- Order book: `GET /v2/l2orderbook/{symbol}` **(verify path)**
- Candles: `GET /v2/history/candles?resolution=1m&symbol=BTCUSD&start=<unix s>&end=<unix s>`
  - resolutions from `1m` to `1w`; at most **2,000 candles per call** (page by time)
  - symbol prefixes: `MARK:BTCUSD` (mark price), `FUNDING:`, `OI:`
  - Public, no key needed. KAVACH fetches the Oct 2025 crash from production this way (read-only).
- Crash window to fetch: 10 Oct 2025 18:00 UTC to 11 Oct 2025 00:00 UTC (02:45 IST on 11 Oct = 21:15 UTC on 10 Oct).

## 9. WebSocket

Auth message (private socket):
```json
{"type": "key-auth", "payload": {"api-key": "...", "timestamp": "...", "signature": "..."}}
```
signature = HMAC-SHA256(secret, `"GET" + timestamp + "/live"`)

Subscribe:
```json
{"type": "subscribe", "payload": {"channels": [{"name": "ticker", "symbols": ["BTCUSD"]}]}}
```
- Public channels: `ticker`, `ob_l1`, `ob_l2`, `ob_updates`, `trades`, `mark_price`, `candlestick_${resolution}`, `spot_price`, `funding_rate`, `product_updates`, `system_status`
- Private channels: `margins`, `positions`, `orders`, `user_trades`, `v2/user_trades`, `portfolio_margins`, `mmp_trigger`
- Limits: 150 connections per 5 minutes per IP. Idle connections drop after 60 s.
- Send `{"type": "enable_heartbeat"}`; the server then sends a heartbeat every 30 s. Reconnect if nothing arrives for 35 s.

## 10. Official MCP server (delta-exchange-mcp)

- Run: `uvx delta-exchange-mcp` (pin 0.4.2 or newer). MIT licence, beta.
- Env: `DELTA_API_KEY`, `DELTA_API_SECRET`, `DELTA_MCP_ENV` = `india_prod` (default) | `india_testnet` | `india_devnet`.
- README: "There is no mode to set and no restart to do: save a key with Trading permission and the order tools are there." and "The key's permissions are the only gate." It also says: no rehearsal, no confirmation, no caps.
- There is **no documented base-URL override**, so it cannot be pointed at the KAVACH proxy without a fork. Our agent demo uses our own MCP server with the same tool names, routed through KAVACH.
- `close_all_positions` closes the whole account.
- (An outside review claimed a `DELTA_MCP_MODE=trade` flag exists. The README says the opposite. Do not use that flag.)

## 11. Algo Marketplace

- A subscriber picks a strategy in AlgoHub, accepts the Marketplace agreement and subscribes. Delta's own copy engine mirrors the creator's trades (leverage, size, direction) into the subscriber's account. The subscriber sets capital and a trailing stop between 5% and 95%.
- **No subscriber API key is involved.** So in production KAVACH checks copies at the copy engine (principal = strategy), not at a key. In our demo the copy engine is a simulator that sends each mirrored order through the same Cedar check.

## 12. Gotchas we expect

1. Sign the exact body string you send. Re-serializing JSON changes spacing and breaks the signature.
2. Timestamp drift over 5 s gives signature errors. Sync the clock.
3. Missing `User-Agent` gives errors that look like auth failures.
4. Size is contracts, not BTC. 0.05 BTC on BTCUSD = 50 contracts.
5. Limit prices must respect the tick size and be strings.
6. Testnet product IDs and symbols differ from production. Never hard-code IDs: load `/v2/products` at start-up.
7. A Trading key used from a non-whitelisted IP fails even on testnet.
8. Positions from `/v2/positions/margined` can lag; prefer WebSocket `positions` and `orders` events.
9. Retries without `client_order_id` create duplicates when the first request actually went through (this is exactly the bug in our demo bot).
