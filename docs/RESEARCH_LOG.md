# Research log

Facts we checked against primary sources before building on them. Each row says what we confirmed, whether it
confirms or corrects `docs/DELTA_API_NOTES.md`, and where it comes from. All rows were checked on 13 Dec 2026.
When a source changes later, add a new row with the new date instead of editing an old one.

Status: **confirmed** = matches our notes; **corrected** = our notes were wrong or incomplete and are fixed;
**new** = not in our notes before; **contradiction** = two official sources disagree.

## Delta Exchange India REST API

| # | Fact | Status | Source |
|---|---|---|---|
| D1 | Signed requests send `api-key`, `timestamp`, `signature` and a `User-Agent`; bodies are JSON. Without a User-Agent the CDN answers 403 "Request blocked by CDN". | confirmed | https://docs.delta.exchange/#creating-a-request, https://docs.delta.exchange/#request-forbidden-error |
| D2 | Signature = hex HMAC-SHA256 with the API secret over `method + timestamp + requestPath + query params + body`; the timestamp is the same value as the header. | confirmed | https://docs.delta.exchange/#signing-a-message |
| D3 | `timestamp` is Unix time in seconds (the docs' own code uses `str(int(time.time()))`); a signature that arrives more than 5 seconds after it was made is rejected. | confirmed | https://docs.delta.exchange/#signatureexpired-error |
| D4 | India testnet REST is `https://cdn-ind.testnet.deltaex.org`; India production REST is `https://api.india.delta.exchange`. | confirmed | https://docs.delta.exchange/, https://github.com/delta-exchange/python-rest-client |
| D5 | Trading keys need whitelisted IPs, and only IP addresses in India can be whitelisted, for Trading and Read-only keys alike (institutional accounts excepted). The REST error `ip_not_whitelisted_for_api_key` includes the caller's IP. | corrected | https://docs.delta.exchange/#generating-an-api-key, https://docs.delta.exchange/#ip-not-whitelisted-error |
| D6 | Rate limit: 20,000 weight per fixed 5-minute window, counted per user for signed requests and per IP otherwise. Weights: 3 products, orderbook, tickers, open orders, positions, balances, candles; 5 place, edit or delete order; 10 order history, fills, transaction logs; 25 batch orders; 1 anything else. | confirmed | https://docs.delta.exchange/#rate-limits |
| D7 | On HTTP 429 the `X-RATE-LIMIT-RESET` header gives the time left in milliseconds. `GET /v2/rate_limits/quota` returns `current_quota` and `remaining_time_in_milliseconds`. | corrected | https://docs.delta.exchange/#rate-limits, https://docs.delta.exchange/#get-current-rate-limit-quota |
| D8 | Matching-engine limit: 500 operations per second per product; a batch of 50 orders counts as 50 operations. | confirmed | https://docs.delta.exchange/#product |
| D9 | `POST /v2/orders` fields: `product_id` or `product_symbol`, integer `size`, `side`, `order_type` (`limit_order` or `market_order`), string `limit_price`, `time_in_force`, `post_only`, `reduce_only`, `client_order_id`, stop and bracket fields, `mmp` (`disabled`, `mmp1` to `mmp5`), `cancel_orders_accepted`. | confirmed | https://docs.delta.exchange/#place-order |
| D10 | `time_in_force` is `gtc` or `ioc`; `fok` was removed on 1 May 2024. Batch create does not accept `ioc`. | corrected | https://docs.delta.exchange/#01-05-2024, https://docs.delta.exchange/#create-batch-orders |
| D11 | `client_order_id` is at most 32 characters and must be unique across the user's open orders. | confirmed | https://docs.delta.exchange/#tocScreateorderrequest, https://docs.delta.exchange/#31-08-26 |
| D12 | Cancel all: `DELETE /v2/orders/all` with `product_id` or a comma-separated `contract_types` (if both are sent, `product_id` wins; if neither, every open order is cancelled) and flags `cancel_limit_orders`, `cancel_stop_orders`, `cancel_reduce_only_orders`. | confirmed | https://docs.delta.exchange/#cancel-all-open-orders |
| D13 | Batch orders: all orders in one call must be for the same contract, at most 50 per call. | confirmed | https://docs.delta.exchange/#create-batch-orders |
| D14 | `GET /v2/positions` needs `product_id` or `underlying_asset_symbol` (send exactly one). `GET /v2/positions/margined` takes optional `product_ids` (at most 10) and `contract_types`. | confirmed | https://docs.delta.exchange/#get-position, https://docs.delta.exchange/#get-margined-positions |
| D15 | `POST /v2/positions/close_all` body `{close_all_portfolio, close_all_isolated, user_id}` (all required). Since 16 Oct 2026 it closes positions in live products only, skips halted or auction products (listed in `result.skipped_products`) and does not cancel open orders. | corrected | https://docs.delta.exchange/#close-all-positions, https://docs.delta.exchange/#16-10-26 |
| D16 | Leverage: `POST /v2/products/{product_id}/orders/leverage` with body `{"leverage": "<string>"}`. | confirmed | https://docs.delta.exchange/#change-order-leverage |
| D17 | `GET /v2/products` filters: `contract_types` (comma-separated, e.g. `perpetual_futures,call_options,put_options`), `states` (`upcoming,live,expired,settled`), `expiry` (YYYY-MM-DD), `page_size` (default 100), `after`/`before` cursors. BTCUSD on production: id 27, contract value 0.001 BTC, tick size 0.5. | confirmed | https://docs.delta.exchange/#get-list-of-products |
| D18 | Tickers carry `greeks.{delta,gamma,rho,theta,vega}` and `quotes.{best_bid,best_ask,bid_iv,ask_iv,bid_size,ask_size}` as strings; the WebSocket `ticker` payload adds `qiv = [ask_iv, bid_iv, mark_iv]`. Ticker filters: `contract_types`, `underlying_asset_symbols`, `expiry_date` (DD-MM-YYYY). | confirmed | https://docs.delta.exchange/#get-tickers-for-products, https://docs.delta.exchange/#ticker |
| D19 | L2 order book: `GET /v2/l2orderbook/{symbol}`. | confirmed | https://docs.delta.exchange/#get-l2-orderbook |
| D20 | Candles: `GET /v2/history/candles` with `resolution` (1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 1d, 1w), `symbol` (prefixes `MARK:`, `FUNDING:`, `OI:`), `start` and `end` in Unix seconds; at most 2,000 candles per response. | confirmed | https://docs.delta.exchange/#get-historical-ohlc-candles |
| D21 | Decimals (prices) come back as strings and should be sent as strings; integers such as `size` and `product_id` are unquoted. API timestamps are ISO 8601 unless stated; order and fill timestamps are microsecond integers. | new | https://docs.delta.exchange/#numbers, https://docs.delta.exchange/#timestamps, https://docs.delta.exchange/#orders |
| D22 | Market maker protection (`PUT /v2/users/update_mmp`, `mmp_trigger` channel) is available to registered market makers by default; limits are set per asset by hand. | confirmed | https://docs.delta.exchange/#update-mmp-config, https://docs.delta.exchange/#mmp-trigger |
| D23 | Live check on 13 Dec 2026: production `GET /v2/history/candles` (unsigned, with a User-Agent) still serves 1-minute candles for October 2025: `BTCUSD` and `MARK:BTCUSD` from 7 Oct 00:00 to 11 Oct 06:00 UTC, 6,121 each, no missing minute. The crash low on `BTCUSD` is 101,684.5 at 21:20 UTC on 10 Oct, 13.1% under the 20:00 to 20:30 high. Saved as `kavach/sims/data/btc_oct2025_1m.parquet`. | confirmed | https://api.india.delta.exchange/v2/history/candles, `tests/sims/test_candles.py` |

## Dead Man's Switch (heartbeat)

| # | Fact | Status | Source |
|---|---|---|---|
| H1 | Create: `POST /v2/heartbeat/create` with `heartbeat_id`, `impact` (`contracts` or `products`; it was low/medium/high before 16 Oct 2026), `contract_types` (required for `contracts`), optional `underlying_assets`, `product_symbols` (required for `products`) and `config: [{action, unhealthy_count, value}]`, where action is `cancel_orders` or `spreads` and `value` is required for `spreads`. | corrected | https://docs.delta.exchange/#create-heartbeat, https://docs.delta.exchange/#16-10-26 |
| H2 | Acknowledge: `POST /v2/heartbeat` with `heartbeat_id` and `ttl` in milliseconds; `ttl: 0` disables the heartbeat. Delta recommends an acknowledgement about every 30 s. `GET /v2/heartbeat` returns `status`, `last_ack` and `next_ack_required_by`. | corrected | https://docs.delta.exchange/#heartbeat-acknowledgment, https://docs.delta.exchange/#best-practices, https://docs.delta.exchange/#get-heartbeats |

## WebSocket

| # | Fact | Status | Source |
|---|---|---|---|
| W1 | Endpoints: private `wss://socket-ind.testnet.deltaex.org` (testnet) and `wss://socket.india.delta.exchange` (production); public `wss://socket-ind-pub.testnet.deltaex.org` and `wss://public-socket.india.delta.exchange`. | confirmed | https://docs.delta.exchange/#websocket-feed |
| W2 | Limits: 150 connections per 5 minutes per IP (HTTP 429 beyond that; wait 5 to 10 minutes); a connection with no activity in its first 60 s is dropped. | confirmed | https://docs.delta.exchange/#websocket-feed |
| W3 | Auth: `{"type": "key-auth", "payload": {"api-key", "timestamp", "signature"}}` with the signature over `"GET" + timestamp + "/live"`. The older `auth` type was retired on 31 Oct 2026. Failure replies carry statuses such as `invalid_signature`, `ip_not_whitelisted`, `api_key_not_found`. | corrected | https://docs.delta.exchange/#authenticating, https://docs.delta.exchange/#14-10-26 |
| W4 | Subscribe with `{"type": "subscribe", "payload": {"channels": [{"name": ..., "symbols": [...]}]}}`. Private channels send nothing unless `symbols` is given; `["all"]` and category names such as `["perpetual_futures"]` work. | confirmed | https://docs.delta.exchange/#subscribe, https://docs.delta.exchange/#positions |
| W5 | Heartbeat: send `{"type": "enable_heartbeat"}` and reconnect if no heartbeat arrives for 35 s (ping/pong is the alternative). | confirmed | https://docs.delta.exchange/#heartbeat-recommended |
| W6 | The old channels `l1_orderbook`, `l2_orderbook` and `l2_update` were retired on 31 Oct 2026; use `ob_l1` (every 100 ms, at most 5 s apart), `ob_l2` and `ob_updates` on the public endpoint. `ticker` publishes every 5 s; `mark_price` symbols are prefixed `MARK:`. | corrected | https://docs.delta.exchange/#14-10-26, https://docs.delta.exchange/#ob_l1, https://docs.delta.exchange/#ticker, https://docs.delta.exchange/#mark_price |
| W7 | Private channels we use: `positions` (snapshot, then updates), `orders` (snapshot, per-symbol `seq_no`, reasons fill, stop_*, liquidation, self_trade), `v2/user_trades` (fills with a per-symbol `sequence_id` that resets after a restart, reasons normal, adl, liquidation), `margins`. | confirmed | https://docs.delta.exchange/#private-channels-2 |

## Delta client and MCP server

| # | Fact | Status | Source |
|---|---|---|---|
| M1 | The official client `delta-rest-client` 1.0.14 signs `method + timestamp + path + query_string + body` with a seconds timestamp, compact JSON (`separators=(",", ":")`) and its own User-Agent. | confirmed | https://github.com/delta-exchange/python-rest-client |
| M2 | `delta-exchange-mcp` 0.7.2 (29 Oct 2026, MIT, beta) runs with `uvx delta-exchange-mcp`; env `DELTA_API_KEY`, `DELTA_API_SECRET`, `DELTA_MCP_ENV` = `india_prod` (default), `india_testnet` or `india_devnet`. | corrected | https://github.com/delta-exchange/delta-exchange-mcp, https://pypi.org/project/delta-exchange-mcp/ |
| M3 | Its code has no base-URL override: the host comes only from `DELTA_MCP_ENV`. | confirmed | https://github.com/delta-exchange/delta-exchange-mcp/blob/main/src/delta_exchange_mcp/config.py |
| M4 | In the released code, trading tools register whenever a key is set (a read-only key too; Delta then rejects the order), so the key's permissions are the boundary. Delta's API docs page instead says trading tools need `DELTA_MCP_MODE=trade`; the v0.7.2 code does not read that variable. | contradiction | https://github.com/delta-exchange/delta-exchange-mcp/blob/main/src/delta_exchange_mcp/server.py, https://docs.delta.exchange/#mcp-server |
| M5 | Trading tool names: place_order, edit_order, cancel_order, cancel_all_orders, place_batch_orders, edit_batch_orders, cancel_batch_orders, place_bracket_order, edit_bracket_order, set_product_leverage, adjust_position_margin, close_all_positions, configure_auto_topup. `close_all_positions` takes no arguments and closes the whole account. | new | https://github.com/delta-exchange/delta-exchange-mcp/tree/main/src/delta_exchange_mcp/tools |

## Cedar and cedarpy

| # | Fact | Status | Source |
|---|---|---|---|
| C1 | cedarpy 4.12.2 (14 Oct 2026) ships wheels for Windows x86-64, Linux and macOS for CPython 3.10 to 3.14, so no WSL is needed. | new | https://pypi.org/project/cedarpy/#files |
| C2 | `is_authorized(request, policies, entities, schema=None, verbose=False)` returns `AuthzResult` with `decision` (Allow, Deny or NoDecision), `allowed`, `diagnostics.reasons`, `diagnostics.errors` and `metrics`; `is_authorized_batch` takes a list of requests. | new | https://github.com/k9securityio/cedar-py |
| C3 | `diagnostics.reasons` lists positional policy ids (`policy0`, ...); the `@id("...")` value of each deciding policy is in `diagnostics.id_annotations_by_reason`. | new | https://github.com/k9securityio/cedar-py/blob/main/tests/unit/test_authorize.py |
| C4 | `PolicySet.from_str`, `Schema.from_str` and `Entities.from_json_str` parse once for reuse across calls; the README reports about 9x faster calls on a 60-rule policy set. | new | https://github.com/k9securityio/cedar-py |
| C5 | A policy whose evaluation errors (missing attribute, Long overflow) is skipped, so an erroring forbid does not block. A float in the context gives NoDecision. | new | https://docs.cedarpolicy.com/policies/syntax-datatypes.html, https://github.com/k9securityio/cedar-py/blob/main/tests/unit/test_authorize.py |
| C6 | Cedar `Long` is a signed 64-bit integer and there is no float type (only the decimal extension); forbid overrides permit; no matching permit means deny; annotations do not change evaluation. | confirmed | https://docs.cedarpolicy.com/policies/syntax-policy.html, https://docs.cedarpolicy.com/policies/syntax-datatypes.html |
| C7 | `validate_policies(policies, schema)` checks policies against a schema; a schema may be JSON or the human-readable format. | new | https://github.com/k9securityio/cedar-py |

## Forecasting and conformal methods

| # | Fact | Status | Source |
|---|---|---|---|
| F1 | Toto 2 models `Datadog/Toto-2.0-4m` (4.1M parameters) and `Datadog/Toto-2.0-22m` (21.9M) exist under Apache-2.0. | confirmed | https://huggingface.co/Datadog/Toto-2.0-4m, https://huggingface.co/Datadog/Toto-2.0-22m |
| F2 | API: `from toto2 import Toto2Model`; `Toto2Model.from_pretrained(...)`; `forecast(inputs, horizon=...)` with `target`, `target_mask` and `series_ids` shaped (batch, variates, time); output is 9 quantiles from 0.1 to 0.9. | new | https://github.com/DataDog/toto |
| F3 | `toto-models` 1.0.0 needs Python 3.12 or newer and PyTorch 2.5 or newer. Only GPU (A100) latencies are published, so we must measure CPU latency ourselves. | new | https://pypi.org/project/toto-models/, https://www.datadoghq.com/blog/ai/toto-2/ |
| F4 | W1-ACAS is "Adaptive Conformal Anomaly Detection with Time Series Foundation Models for Signal Monitoring" (Martinez Gil et al., IBM, ICLR 2026, arXiv 2604.20122). Scores are absolute forecast errors; the p-value is a weighted rank among past scores; every n_b steps the weights move to make recent p-values uniform (1-Wasserstein loss). | new | https://arxiv.org/html/2604.20122 |
| F5 | W1-ACAS defaults: alpha_c 0.01 (n_c = 1/alpha_c - 1 initial unit weights), n_b 10, step 1e-3 with Adam, median of the p-values across horizons. Finite-sample false-alarm control is proven for fixed weights; with learned weights it is shown empirically. | new | https://arxiv.org/html/2604.20122 |
| F6 | IBM's code is `tsfm_public/toolkit/w1acas.py`, driven by the script `notebooks/hfdemo/adaptive_conformal_tsad/main_acas_w1.py` (not a notebook), Apache-2.0. | corrected | https://github.com/ibm-granite/granite-tsfm |
| F7 | ACI (Gibbs and Candes 2021): alpha_{t+1} = alpha_t + gamma (alpha - err_t), where err_t = 1 when the observation falls outside the interval; gamma 0.005 in their experiments; long-run miscoverage converges to alpha without exchangeability. | confirmed | https://arxiv.org/abs/2106.00170 |
| F8 | `toto-models` 1.0.0 only installs `toto-2` 2.0.0, which requires torch >= 2.4, `gluonts[torch]` >= 0.16, jaxtyping, einops, dd-unit-scaling and matplotlib. gluonts pins pandas below 3, so `uv lock` fails against our pandas 3.1.2; on its own (with CPU torch 2.15.0) it resolves to 67 packages. | confirmed | https://pypi.org/pypi/toto-models/json, https://pypi.org/pypi/toto-2/json, `forecast_worker/uv.lock` |
| F9 | Toto 2 reads whole 32-step patches (`config.patch_size = 32`): a context of 47 or 100 steps fails inside einops, 64 or 128 works. Padding the oldest end with values masked out (`target_mask` False, `has_missing_values=True`) forecasts as well as truncating. | confirmed | `forecast_worker/toto_worker.py`, `tests/watch/test_toto_worker_live.py` |
| F10 | Measured on our laptop (CPU, 4 threads): Toto-2.0-4m loads in 0.7 s and forecasts a 4 keys x 6 features x 512 batch (horizon 10) in 37 ms median; 22m takes 104 ms; a 54-key batch 419 ms. Starting the worker process (torch and gluonts imports) took 30 s while the laptop was throttled. | confirmed | `uv run --project forecast_worker python forecast_worker/toto_worker.py --check` |
| F11 | IBM's W1-ACAS code (read from source): p = sum w [past > s] / (1 + sum w) with one weight per recency position (zeros, the newest ceil(1/alpha) set to 1); after every score (stride 1) the last 10 scores' weighted ranks take AdamW steps (lr 1e-3, PyTorch's default weight decay 0.01) on the exact W1 distance to uniform, then a projection onto {0 <= w <= 1, sum w >= ceil(1/alpha - 1)}; the `n_epochs` argument is passed under a key the class does not read, so its default of 2 steps applies; the driver uses the proximity prior and the Cauchy combination across horizons and features; the library returns p-values and does not threshold them. | confirmed | https://github.com/ibm-granite/granite-tsfm/blob/main/tsfm_public/toolkit/w1acas.py, https://github.com/ibm-granite/granite-tsfm/blob/main/tsfm_public/toolkit/conformal.py |
| F12 | Stress on the October 2025 candles: the z-score of raw 5-minute realized volatility exceeds 3 for 21 to 32 minutes on each calm day (8 and 9 Oct); the z-score of its logarithm on mark prices stays under 3 (highest 2.92 and 2.70), first exceeds 3 at 20:52 UTC on 10 Oct (02:22 IST), and the 30-minute drawdown passes 5% at 21:15. Traded-price candles have 71 flat 5-minute windows (mark: 48), which would decide the baseline if floored. | confirmed | `kavach/watch/stress.py`, `tests/watch/test_stress.py` |

## Python tooling

| # | Fact | Status | Source |
|---|---|---|---|
| T1 | mcp 2.3.0: `FastMCP` was renamed `MCPServer` (`from mcp.server import MCPServer`, tools via `@mcp.tool()`); clients use `mcp.Client` with `StdioServerParameters`. | corrected | https://github.com/modelcontextprotocol/python-sdk, https://py.sdk.modelcontextprotocol.io/whats-new/ |
| T2 | astral-sh/setup-uv v10.4.2 is current (commit 36300bab3f61b84e19f32b6bd26b7897f3c7e951) and accepts `version` and `python-version`; actions/checkout v7.0.1 is current (commit 3d3c42e5aac5ba805825da76410c181273ba90b1). | new | https://github.com/astral-sh/setup-uv, https://github.com/actions/checkout/releases |
| T3 | The uv build backend supports a flat layout with `[tool.uv.build-backend] module-root = ""`. | new | https://docs.astral.sh/uv/concepts/build-backend/ |
| T4 | pydantic-settings: `extra` defaults to forbid, `env_ignore_empty` treats empty values as unset, `_env_file=None` skips the .env file, and real environment variables win over the file. | new | https://docs.pydantic.dev/latest/concepts/pydantic_settings/ |
| T5 | duckdb 2.0 removed `fetchone()` from relations (a relation keeps no result between calls); `duckdb.sql(...)` results are read with `fetchall()` or `limit(1).fetchall()`. Observed with duckdb 2.0.1 on Windows. | new | https://pypi.org/project/duckdb/2.0.1/, `tests/test_dependencies.py` |
| T6 | With `-m "not testnet and not replay"` in pytest `addopts`, a `-m testnet` on the command line wins (the last `-m` is used), so `uv run pytest -m testnet` selects only testnet tests. Observed with pytest 9.2.0. | new | https://docs.pytest.org/en/stable/reference/reference.html#confval-addopts |

## Dashboard tooling

| # | Fact | Status | Source |
|---|---|---|---|
| D1 | On 14 Dec 2026 the latest npm releases are react and react-dom 19.3.1, recharts 3.11.3, vite 8.4.2, @vitejs/plugin-react 6.3.1, typescript 7.0.2, tailwindcss and @tailwindcss/vite 4.3.5, @types/react 19.3.3 and @types/react-dom 19.3.0 (`npm view <package> version`). | new | https://www.npmjs.com/package/vite, https://www.npmjs.com/package/recharts, https://www.npmjs.com/package/react |
| D2 | Vite 8.4.2 needs Node `^20.19.0 \|\| >=22.12.0` (its `engines` field); our laptops run Node 20.20.2. Vite 8 warns that `__dirname` in `vite.config.ts` is unsupported by its native config loader and suggests `import.meta.dirname`, which works on Node 20.20.2 (observed). | new | https://www.npmjs.com/package/vite, observed with vite 8.4.2 |
| D3 | `.env` values are not in `process.env` while `vite.config` runs; the config loads them with `loadEnv(mode, dir, prefixes)`, and only `VITE_`-prefixed variables reach client code through `import.meta.env`. A `KAVACH_` value used in `server.proxy` headers therefore stays on the server (the built bundle has no `kavach-admin` string, observed). | confirmed | https://vite.dev/config/#using-environment-variables-in-config, https://vite.dev/guide/env-and-mode#env-variables |
| D4 | actions/setup-node v7.2.0 (2 Dec 2026) is current, commit 8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce; it accepts `node-version`, `cache: npm` and `cache-dependency-path`. | new | https://github.com/actions/setup-node/releases, https://github.com/actions/setup-node/blob/v7.2.0/action.yml |

## Live market data and pre-trade standards (14 Dec 2026)

| # | Fact | Status | Source |
|---|---|---|---|
| M1 | **Production `GET /v2/tickers/BTCUSD` (unsigned) returns:**<br>• `mark_price`, `spot_price`, `close`, `mark_change_24h` and `ltp_change_24h` (already in percent), `mark_high_24h` and `mark_low_24h`, `turnover_usd`, `oi_value_usd`, `funding_rate`, `tick_size` and `product_id` (27);<br>• `quotes.{best_bid, best_ask, bid_size, ask_size, mark_iv}`, and `greeks` (null for perpetuals);<br>• a `price_band` of about ±5% around the mark. | confirmed | https://api.india.delta.exchange/v2/tickers/BTCUSD (observed) |
| M2 | `GET /v2/tickers?contract_types=perpetual_futures` returns every perpetual in one call (251 on 14 Dec 2026). `?contract_types=call_options,put_options&underlying_asset_symbols=BTC` returns the BTC chain (734 tickers) with `greeks.delta` and `quotes.mark_iv`. | confirmed | https://docs.delta.exchange/#get-tickers-for-products (observed) |
| M3 | `GET /v2/products?states=live&contract_types=...` pages with `meta.after`: 1,390 live perpetual and option products, read in 3 calls of 500. | confirmed | https://docs.delta.exchange/#get-list-of-products (observed) |
| M4 | Testnet `GET /v2/tickers/BTCUSD` (product_id 84) has a mark within about 0.1% of production's (it follows the same index) and a much wider book. | confirmed | https://cdn-ind.testnet.deltaex.org/v2/tickers/BTCUSD (observed) |
| M5 | FIA's 2024 best practices list pre-trade controls: maximum order size (the "fat finger" limit, also on order changes), price tolerance and collars, message throttles, kill switches, and enforcement in several independent places. | confirmed | https://fia.org/sites/default/files/2024-07/FIA_WP_AUTOMATED%20TRADING%20RISK%20CONTROLS_FINAL_0.pdf |
| M6 | MiFID II RTS 6 (Regulation 2017/589):<br>• art. 15: price collars, maximum order value and volume, and maximum message limits, with automated rejection;<br>• art. 12: kill functionality (cancel any or all unexecuted orders);<br>• art. 16: real-time monitoring. | confirmed | https://www.legislation.gov.uk/eur/2017/589/article/15/data.html |
| M7 | SEC 15c3-5:<br>• (c)(1)(i): pre-set credit or capital thresholds;<br>• (c)(1)(ii): reject erroneous orders that exceed price or size parameters or duplicate orders;<br>• first enforcement against Knight Capital (2013, over $460M lost in about 45 minutes). | confirmed | https://www.sec.gov/news/press-release/2013-222 |
| M8 | SEBI's retail algo framework, as brokers apply it from 1 Apr 2026:<br>• above 10 orders a second per exchange segment, an algo needs exchange registration and an algo ID;<br>• below that, a generic algo ID applies;<br>• API orders only from a registered static IP. | confirmed | https://support.fyers.in/portal/en/kb/articles/what-are-the-new-sebi-rules-for-retail-algo-trading-from-april-01-2026 |
| M9 | Delta India API keys:<br>• production and testnet (demo account) keys are separate;<br>• trading keys need whitelisted IPs, which must be Indian;<br>• the error `ip_not_whitelisted_for_api_key` includes the caller's IP. | confirmed | https://docs.delta.exchange/, https://www.delta.exchange/algo/delta-exchange-apis |

## Hosting the live link (16 Dec 2026)

| # | Fact | Status | Source |
|---|---|---|---|
| H1 | Cloudflare quick tunnels (`trycloudflare.com`):<br>• no account needed;<br>• at most 200 requests in flight, then 429;<br>• **no Server-Sent Events** (the edge buffers `text/event-stream`);<br>• no uptime guarantee; meant for testing;<br>• a new random address each start. | confirmed | https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/ |
| H2 | Named Cloudflare tunnels are free on every plan and support SSE, but a public hostname must sit on a domain added to Cloudflare. | confirmed | https://developers.cloudflare.com/tunnel/routing/ |
| H3 | Tailscale Funnel:<br>• `tailscale funnel --bg <port>` publishes a local port at `https://<machine>.<tailnet>.ts.net`;<br>• it listens on 443, 8443 or 10000 only, over TLS;<br>• bandwidth limits are not published;<br>• the free Personal plan is for non-commercial use. | confirmed | https://tailscale.com/docs/features/tailscale-funnel, https://tailscale.com/docs/reference/tailscale-cli/funnel |
| H4 | ngrok's free plan:<br>• one automatic dev domain;<br>• 1 GB of outgoing traffic a month;<br>• a browser warning page before a visitor's first view. | confirmed | https://ngrok.com/docs/pricing-limits/free-plan-limits, https://ngrok.com/docs/guides/licensing/ |
| H5 | Render's free web services sleep after 15 minutes without inbound traffic (about a minute to wake). Its regions are Oregon, Ohio, Virginia, Frankfurt and Singapore: none in India. | confirmed | https://render.com/docs/free |
| H6 | Vercel functions run at most 300 s on the Hobby plan. Static outbound IPs are a Pro and Enterprise feature at $100 a month per project. | confirmed | https://vercel.com/docs/functions/configuring-functions/duration, https://vercel.com/docs/networking/static-ips |
| H7 | AWS's Free Plan (accounts from 15 Jul 2025): $100 of credit plus up to $100 more, for six months. Public IPv4 addresses cost $0.005 an hour. | confirmed | https://aws.amazon.com/free/faqs/ |
| H8 | Azure:<br>• the free account gives $200 of credit for 30 days and 12 months of selected services, then pay-as-you-go, and needs a card;<br>• Azure for Students gives $100 for 12 months with no card;<br>• student subscriptions are limited to a few regions Microsoft picks (community reports, not documentation). | confirmed (the region limit: reported) | https://azure.microsoft.com/en-us/pricing/purchase-options/azure-account, https://azure.microsoft.com/en-us/pricing/offers/students/ |
| H9 | Observed on 16 Dec 2026 with cloudflared 2026.12.0:<br>• one quick-tunnel request failed with `429 Tunnelstore request failed`;<br>• three tunnels then registered (at `bom03` and `bom11`), but their names never appeared in DNS, even at trycloudflare.com's own nameserver;<br>• Cloudflare's edge answered HTTP 530 for them;<br>• Cloudflare's status page showed Mumbai (BOM) under maintenance and Tunnel operational. | observed | https://www.cloudflarestatus.com/ |
