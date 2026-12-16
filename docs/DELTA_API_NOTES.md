# Delta Exchange India API: verified notes for KAVACH

Researched from docs.delta.exchange, the delta-exchange-mcp README and Delta's help centre between 24 Nov and 12 Dec 2026,
then re-checked line by line against the live docs and the MCP server source on 13 Dec 2026. Every item that was flagged
for verification is now confirmed or corrected; the evidence, with URLs, is in `docs/RESEARCH_LOG.md`.
Treat every line as "true when checked". If the docs disagree with this file, the docs win: fix this file in the same commit.

Primary sources
- API docs: https://docs.delta.exchange/ (changelog at https://docs.delta.exchange/#changelog)
- Official Python client: https://github.com/delta-exchange/python-rest-client (PyPI: `delta-rest-client`)
- Official MCP server: https://github.com/delta-exchange/delta-exchange-mcp
- Algo Marketplace help page: https://www.delta.exchange/support/solutions/articles/80001185498-how-algo-marketplace-works-on-delta-exchange

## 1. Environments (India only)

| Use | REST base URL | Private WebSocket | Public WebSocket |
|---|---|---|---|
| Testnet (ALL our trading) | `https://cdn-ind.testnet.deltaex.org` | `wss://socket-ind.testnet.deltaex.org` | `wss://socket-ind-pub.testnet.deltaex.org` |
| Production (public GET market data; signed GETs only with a read-only key, never an order) | `https://api.india.delta.exchange` | `wss://socket.india.delta.exchange` | `wss://public-socket.india.delta.exchange` |

- Testnet website: testnet.delta.exchange (also reachable as demo.delta.exchange, where testnet API keys are managed). Testnet keys work only on testnet; production keys only on production.
- Delta Global (`api.delta.exchange`) is a different exchange. Do not use it.
- Delta's servers run in AWS Tokyo, so expect tens of milliseconds of network latency from India.
- All REST paths start with `/v2` (for example `/v2/products`, `/v2/orders`, `/v2/history/candles`).

## 2. Authentication (REST)

Headers on every signed request:
- `api-key`: the key
- `timestamp`: Unix time in **seconds**, as a string **(confirmed: the docs' sample uses `str(int(time.time()))`)**
- `signature`: hex HMAC-SHA256 with the API secret
- `User-Agent`: required. Without it the CDN answers 403 "Request blocked by CDN". Use something like `kavach/0.1`.
- `Content-Type: application/json` for bodies

Signature payload = `method + timestamp + requestPath + queryString + body`
- `method` upper case: `GET`, `POST`, `PUT`, `DELETE`
- `requestPath` includes `/v2/...`
- `queryString` includes the leading `?` when present, empty string otherwise
- `body` is the exact JSON string you send (serialize once, sign that string, send that same string)
- The signature is valid for about **5 seconds**: keep the machine clock synced (NTP). "Signature expired" means clock drift or slow code between signing and sending.

Keys
- Two permission types: Read Data and Trading.
- **Trading keys require whitelisted IPs, and only IP addresses in India can be whitelisted, for Trading and Read-only keys alike** (institutional accounts excepted) **(corrected)**. Errors: REST `ip_not_whitelisted_for_api_key` (the reply includes your IP), WebSocket auth status `ip_not_whitelisted`.
- Practical consequence: the KAVACH proxy must call Delta from a fixed public IP in India (a cloud VM in an Indian region with a static IP), or you must re-whitelist the venue IP on the day. GitHub Actions runners are not in India, so CI never makes signed calls.

## 3. Rate limits

- 20,000 weight per fixed 5-minute window, counted per user for signed requests and per IP otherwise. Over the limit: HTTP 429 with header `X-RATE-LIMIT-RESET` = **milliseconds** until the next request is allowed **(corrected)**.
- `GET /v2/rate_limits/quota` returns `current_quota` and `remaining_time_in_milliseconds` (useful for the dashboard's budget gauge).
- Weights: 3 for products, orderbook, tickers, open orders, positions, balances, candles. 5 for place, edit or delete order (and add position margin). 10 for order history, fills and transaction logs. 25 for batch order calls. Anything else costs 1.
- So about 4,000 single order placements per 5 minutes. Cancelling an order costs 5 weight like any order call (our earlier note that cancels are free is not in the docs).
- Matching engine: 500 operations per second per product; a batch of 50 orders counts as 50 operations.
- KAVACH must read state from the private WebSocket, not by polling REST, so it never spends the user's quota.

## 4. Orders

Place: `POST /v2/orders`. Body fields:
- `product_id` (int) or `product_symbol` (string, e.g. `BTCUSD`)
- `size` (**integer contracts**). BTCUSD perpetual: 1 contract = 0.001 BTC, tick size 0.5, product_id 27 on production. Testnet IDs differ: look them up with `GET /v2/products`.
- `side`: `buy` or `sell`
- `order_type`: `limit_order` or `market_order`
- `limit_price` (string)
- `time_in_force`: `gtc` or `ioc` only **(confirmed: `fok` was removed on 1 May 2024)**
- `post_only` (bool), `reduce_only` (bool)
- `client_order_id` (string, **at most 32 characters**, unique across your open orders; use it for idempotent retries) **(confirmed)**
- stop fields: `stop_order_type` (`stop_loss_order`, `take_profit_order`), `stop_price`, `trail_amount`, `stop_trigger_method` (`mark_price`, `last_traded_price`, `spot_price`)
- bracket fields: `bracket_*` (attach take-profit and stop-loss legs)
- `mmp`: `disabled` or `mmp1` to `mmp5`
- `cancel_orders_accepted`
- Prices and other decimals are strings; `size` and `product_id` are integers.

Other order endpoints
- Edit: `PUT /v2/orders`
- Cancel: `DELETE /v2/orders` with `{id, client_order_id, product_id}`
- Cancel all: `DELETE /v2/orders/all` with `product_id` or a comma-separated `contract_types` string, plus flags `cancel_limit_orders`, `cancel_stop_orders`, `cancel_reduce_only_orders` **(confirmed)**. If both are sent, `product_id` wins; if neither, every open order is cancelled. **The flags are not optional in practice:** with none of them set, testnet answers HTTP 200 and cancels nothing (checked 16 Dec 2026), so always send the kinds to cancel.
- Batch: `POST`, `PUT`, `DELETE /v2/orders/batch`: at most 50 orders, all for the same contract; `ioc` is not accepted for batch create
- Open orders: `GET /v2/orders`

## 5. Positions and leverage

- `GET /v2/positions/margined`: all margined positions, may lag up to about 10 s. Optional filters `product_ids` (at most 10) and `contract_types`.
- `GET /v2/positions`: real time; needs `product_id` or `underlying_asset_symbol` (send exactly one) **(confirmed)**
- `POST /v2/positions/close_all` with `{close_all_portfolio, close_all_isolated, user_id}` (all required): closes every position on the account. KAVACH treats it as the most dangerous call. Since 16 Oct 2026 it closes positions in live products only, skips halted or auction products (listed in `result.skipped_products`) and **does not cancel open orders** **(corrected)**.
- Set leverage: `POST /v2/products/{product_id}/orders/leverage` with `{"leverage": "<string>"}`

## 6. Dead Man's Switch (heartbeat)

- Create: `POST /v2/heartbeat/create` with `{heartbeat_id, impact, contract_types, underlying_assets, product_symbols, config: [{action, unhealthy_count, value}]}` **(corrected)**:
  - `impact` is `contracts` (every product matching `contract_types` and the optional `underlying_assets`) or `products` (only `product_symbols`); it was low/medium/high before 16 Oct 2026.
  - `action` is `cancel_orders` or `spreads`; `value` is required only for `spreads`.
  - `default_ttl` appears only in the endpoint example, yet it is **required**: without it testnet answers HTTP 400 `bad_schema` **(checked on testnet, 16 Dec 2026)**. `product_symbols` and `config[].value` may be left out for `contracts` and `cancel_orders`.
  - Creating an id that already exists is accepted, so a restarted client can simply create again. There is no delete endpoint: an acknowledgement with `ttl: 0` leaves a heartbeat inert (`GET /v2/heartbeat?user_id=...` then shows no status and no `next_ack_required_by`).
- Acknowledge (keep alive): `POST /v2/heartbeat` with `{heartbeat_id, ttl}`; `ttl` is in **milliseconds** and `0` disables the heartbeat. Delta recommends an acknowledgement about every 30 s.
- Read: `GET /v2/heartbeat` returns `status`, `last_ack` and `next_ack_required_by`.
- When acknowledgements stop, Delta **cancels open orders** in scope. It never closes positions.
- There is no endpoint called "cancel-after". Do not use that name anywhere.
- KAVACH uses this as its own fail-safe: the watcher keeps a heartbeat alive; if the watcher dies, Delta cancels the open orders.

## 7. Market Maker Protection (MMP)

- `PUT /v2/users/update_mmp` with `{asset, window_interval, freeze_interval, trade_limit, delta_limit, vega_limit, mmp}`; reset with `PUT /v2/users/reset_mmp`.
- Available to registered market makers by default. Limits are per underlying asset and set by hand. **(confirmed)**
- Private channel `mmp_trigger` reports triggers.
- KAVACH's difference: limits are learned per key, cover every client type and every product, and also cover Marketplace strategies.

## 8. Market data

- Products: `GET /v2/products` with filters `contract_types` (comma-separated, e.g. `perpetual_futures,call_options,put_options`), `states` (`upcoming,live,expired,settled`), `expiry` (YYYY-MM-DD), `page_size` (default 100) and `after`/`before` cursors **(confirmed)**
- Tickers: `GET /v2/tickers` (filters `contract_types`, `underlying_asset_symbols`, `expiry_date` as DD-MM-YYYY) and `GET /v2/tickers/{symbol}`. Option tickers carry `greeks.{delta,gamma,rho,theta,vega}` and `quotes.{best_bid,best_ask,bid_iv,ask_iv,bid_size,ask_size}`, all strings; the WebSocket `ticker` payload also has `qiv = [ask_iv, bid_iv, mark_iv]` **(confirmed)**. Check a live testnet option ticker for the REST mark-IV field before Phase 3 relies on it.
- Order book: `GET /v2/l2orderbook/{symbol}` **(confirmed)**
- Candles: `GET /v2/history/candles?resolution=1m&symbol=BTCUSD&start=<unix s>&end=<unix s>`
  - resolutions `1m`, `3m`, `5m`, `15m`, `30m`, `1h`, `2h`, `4h`, `6h`, `1d`, `1w`; at most **2,000 candles per call** (page by time)
  - symbol prefixes: `MARK:BTCUSD` (mark price), `FUNDING:`, `OI:`
  - Public, no key needed. KAVACH fetches the Oct 2025 crash from production this way (read-only).
- Crash window to fetch: 10 Oct 2025 18:00 UTC to 11 Oct 2025 00:00 UTC (02:45 IST on 11 Oct = 21:15 UTC on 10 Oct).

## 9. WebSocket

Auth message (private socket):
```json
{"type": "key-auth", "payload": {"api-key": "...", "timestamp": "...", "signature": "..."}}
```
signature = HMAC-SHA256(secret, `"GET" + timestamp + "/live"`), timestamp in seconds. The older `auth` message type was
retired on 31 Oct 2026 **(corrected)**. A failed auth replies with `success: false` and a status such as
`invalid_signature`, `ip_not_whitelisted` or `api_key_not_found`.

Subscribe:
```json
{"type": "subscribe", "payload": {"channels": [{"name": "ticker", "symbols": ["BTCUSD"]}]}}
```
- Private channels send nothing unless `symbols` is given: a list of symbols, `["all"]` or category names such as `["perpetual_futures"]`.
- Public channels (on the public endpoint): `ticker` (every 5 s), `ob_l1` (every 100 ms, at most 5 s apart), `ob_l2`, `ob_updates`, `trades`, `mark_price` (symbols prefixed `MARK:`), `candlestick_${resolution}`, `spot_price`, `funding_rate`, `product_updates`, `system_status`. The old `l1_orderbook`, `l2_orderbook` and `l2_update` channels were retired on 31 Oct 2026 **(corrected)**.
- Private channels: `margins`, `positions` (snapshot, then updates), `orders` (snapshot, per-symbol `seq_no`), `user_trades`, `v2/user_trades` (faster, no commission, per-symbol `sequence_id` that resets after a restart), `portfolio_margins`, `mmp_trigger`
- Limits: 150 connections per 5 minutes per IP (HTTP 429; then wait 5 to 10 minutes). A connection with no activity in its first 60 s is dropped.
- Send `{"type": "enable_heartbeat"}`; reconnect if no heartbeat arrives for 35 s.

## 10. Official MCP server (delta-exchange-mcp)

- Run: `uvx delta-exchange-mcp` (0.7.2, released 29 Oct 2026). MIT licence, beta. Keys can also live in `~/.delta-exchange-mcp/config.env`.
- Env: `DELTA_API_KEY`, `DELTA_API_SECRET`, `DELTA_MCP_ENV` = `india_prod` (default) | `india_testnet` | `india_devnet` (hosts `https://api.india.delta.exchange/v2`, `https://cdn-ind.testnet.deltaex.org/v2`, `https://cdn-ind.devnet.deltaex.org/v2`).
- In the 0.7.2 code the trading tools register whenever a key is set (even a read-only key; Delta then rejects the order): the key's own permissions are the boundary. **Contradiction:** Delta's API docs page (https://docs.delta.exchange/#mcp-server) says trading tools need `DELTA_MCP_MODE=trade`, but the released code does not read that variable. On stage, say "in delta-exchange-mcp 0.7.2".
- There is **no base-URL override** in the code (the host comes only from `DELTA_MCP_ENV`), so it cannot be pointed at the KAVACH proxy without a fork. Our agent demo uses our own MCP server with the same tool names, routed through KAVACH.
- Trading tool names: `place_order`, `edit_order`, `cancel_order`, `cancel_all_orders`, `place_batch_orders`, `edit_batch_orders`, `cancel_batch_orders`, `place_bracket_order`, `edit_bracket_order`, `set_product_leverage` (not `set_leverage`), `adjust_position_margin`, `close_all_positions`, `configure_auto_topup`.
- `close_all_positions` takes no arguments and closes the whole account (portfolio and isolated); it is never retried automatically.

## 11. Algo Marketplace

- A subscriber picks a strategy in AlgoHub, accepts the Marketplace agreement and subscribes. Delta's own copy engine mirrors the creator's trades (leverage, size, direction) into the subscriber's account. The subscriber sets capital and a trailing stop between 5% and 95%.
- **No subscriber API key is involved.** So in production KAVACH checks copies at the copy engine (principal = strategy), not at a key. In our demo the copy engine is a simulator that sends each mirrored order through the same Cedar check.

## 12. Gotchas we expect

1. Sign the exact body string you send. Re-serializing JSON changes spacing and breaks the signature.
2. Timestamp drift over 5 s gives signature errors. Sync the clock.
3. Missing `User-Agent` gives a 403 "Request blocked by CDN" that looks like an auth failure.
4. Size is contracts, not BTC. 0.05 BTC on BTCUSD = 50 contracts.
5. Limit prices must respect the tick size and be strings.
6. Testnet product IDs and symbols differ from production. Never hard-code IDs: load `/v2/products` at start-up.
7. A Trading key used from a non-whitelisted IP fails even on testnet, and only Indian IPs can be whitelisted.
8. Positions from `/v2/positions/margined` can lag; prefer WebSocket `positions` and `orders` events.
9. Retries without `client_order_id` create duplicates when the first request actually went through (this is exactly the bug in our demo bot).
10. `X-RATE-LIMIT-RESET` is in milliseconds, not seconds.
11. `close_all` does not cancel open orders: when flattening, cancel them separately with `DELETE /v2/orders/all`.
