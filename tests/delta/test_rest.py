"""REST client behaviour against a mocked Delta: exact signed bytes, safe retries, typed errors."""

import hashlib
import hmac
import json

import httpx
import pytest
import respx

from kavach.delta.errors import (
    DeltaAuthError,
    DeltaBadRequest,
    DeltaForbidden,
    DeltaIPNotWhitelisted,
    DeltaRateLimited,
    DeltaServerError,
    DeltaTimeout,
)
from kavach.delta.ratelimit import RateLimiter
from kavach.delta.rest import DeltaRest
from kavach.delta.signing import USER_AGENT, ProductionSigningRefused

TESTNET = "https://cdn-ind.testnet.deltaex.org"
SECRET = "unit-test-secret"
ORDER = {"product_symbol": "BTCUSD", "size": 1, "side": "buy", "order_type": "limit_order", "limit_price": "50000"}
OK_ORDER = {"success": True, "result": {"id": 101, "state": "open", "client_order_id": "kv-1"}}
# One shared client: building an AsyncClient costs about a second of TLS setup on Windows. respx still intercepts it.
HTTP = httpx.AsyncClient()


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def client(clock):
    limiter = RateLimiter(clock=clock, sleep=clock.sleep)
    return DeltaRest(TESTNET, "key-1", SECRET, client=HTTP, limiter=limiter, sleep=clock.sleep)


def _expected_signature(request: httpx.Request) -> str:
    query = f"?{request.url.query.decode()}" if request.url.query else ""
    payload = request.method + request.headers["timestamp"] + request.url.path + query + request.content.decode()
    return hmac.new(SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()


@respx.mock
async def test_signed_body_is_byte_identical_to_the_body_sent(client):
    route = respx.post(f"{TESTNET}/v2/orders").mock(return_value=httpx.Response(200, json=OK_ORDER))
    assert await client.place_order(ORDER) == OK_ORDER
    request = route.calls.last.request
    assert request.content == json.dumps(ORDER, separators=(",", ":")).encode()
    assert request.headers["signature"] == _expected_signature(request)
    assert request.headers["User-Agent"] == USER_AGENT


@respx.mock
async def test_query_string_sent_is_the_one_signed(client):
    route = respx.get(f"{TESTNET}/v2/orders").mock(
        return_value=httpx.Response(200, json={"success": True, "result": []})
    )
    await client.get_open_orders(product_ids=[27, 28])
    request = route.calls.last.request
    assert request.url.query == b"product_ids=27%2C28&states=open%2Cpending"
    assert request.headers["signature"] == _expected_signature(request)


@respx.mock
async def test_order_without_client_order_id_is_never_resent_after_a_timeout(client):
    route = respx.post(f"{TESTNET}/v2/orders").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(DeltaTimeout):
        await client.place_order(ORDER)
    assert route.call_count == 1


@respx.mock
async def test_order_with_client_order_id_is_looked_up_before_one_resend(client):
    post = respx.post(f"{TESTNET}/v2/orders").mock(
        side_effect=[httpx.ReadTimeout("slow"), httpx.Response(200, json=OK_ORDER)]
    )
    lookup = respx.get(f"{TESTNET}/v2/orders/client_order_id/kv-1").mock(
        return_value=httpx.Response(404, json={"success": False, "error": {"code": "not_found"}})
    )
    result = await client.place_order({**ORDER, "client_order_id": "kv-1"})
    assert result == OK_ORDER
    assert lookup.call_count == 1
    assert post.call_count == 2


@respx.mock
async def test_order_found_by_the_lookup_is_not_resent(client):
    post = respx.post(f"{TESTNET}/v2/orders").mock(side_effect=httpx.ReadTimeout("slow"))
    respx.get(f"{TESTNET}/v2/orders/client_order_id/kv-1").mock(return_value=httpx.Response(200, json=OK_ORDER))
    result = await client.place_order({**ORDER, "client_order_id": "kv-1"})
    assert result["result"]["id"] == 101
    assert post.call_count == 1


@respx.mock
async def test_gets_retry_server_errors_with_backoff(client, clock):
    route = respx.get(f"{TESTNET}/v2/tickers/BTCUSD").mock(
        side_effect=[
            httpx.Response(500),
            httpx.Response(502),
            httpx.Response(200, json={"success": True, "result": {}}),
        ]
    )
    await client.get_ticker("BTCUSD")
    assert route.call_count == 3
    assert clock.slept == [0.25, 0.5]


@respx.mock
async def test_gets_give_up_after_the_retry_budget(client):
    respx.get(f"{TESTNET}/v2/tickers/BTCUSD").mock(return_value=httpx.Response(503))
    with pytest.raises(DeltaServerError):
        await client.get_ticker("BTCUSD")


@pytest.mark.parametrize(
    ("status", "payload", "error_class"),
    [
        (401, {"success": False, "error": {"code": "invalid_api_key"}}, DeltaAuthError),
        (401, {"error": "SignatureExpired", "message": "expired"}, DeltaAuthError),
        (401, {"success": False, "error": {"code": "ip_not_whitelisted_for_api_key"}}, DeltaIPNotWhitelisted),
        (403, {"error": "Forbidden", "message": "Request blocked by CDN"}, DeltaForbidden),
        (400, {"success": False, "error": {"code": "insufficient_margin"}}, DeltaBadRequest),
        (500, None, DeltaServerError),
    ],
)
@respx.mock
async def test_errors_are_typed_and_carry_no_secrets(client, status, payload, error_class):
    respx.post(f"{TESTNET}/v2/orders").mock(return_value=httpx.Response(status, json=payload))
    with pytest.raises(error_class) as excinfo:
        await client.place_order(ORDER)
    assert excinfo.value.status_code == status
    assert SECRET not in str(excinfo.value)
    assert "key-1" not in str(excinfo.value)


@respx.mock
async def test_a_429_raises_and_pauses_the_limiter(client, clock):
    respx.post(f"{TESTNET}/v2/orders").mock(
        return_value=httpx.Response(429, json={"success": False}, headers={"X-RATE-LIMIT-RESET": "1500"})
    )
    with pytest.raises(DeltaRateLimited) as excinfo:
        await client.place_order(ORDER)
    assert excinfo.value.reset_ms == 1500
    await client.limiter.acquire(1)
    assert clock.slept == [pytest.approx(1.5)]


@respx.mock
async def test_close_all_refuses_without_confirm(client):
    route = respx.post(f"{TESTNET}/v2/positions/close_all")
    with pytest.raises(ValueError, match="confirm=True"):
        await client.close_all_positions()
    assert route.call_count == 0


@respx.mock
async def test_close_all_resolves_the_user_and_closes_everything(client):
    respx.get(f"{TESTNET}/v2/users/trading_preferences").mock(
        return_value=httpx.Response(200, json={"success": True, "result": {"user_id": 42}})
    )
    route = respx.post(f"{TESTNET}/v2/positions/close_all").mock(
        return_value=httpx.Response(200, json={"success": True})
    )
    await client.close_all_positions(confirm=True)
    assert json.loads(route.calls.last.request.content) == {
        "close_all_portfolio": True,
        "close_all_isolated": True,
        "user_id": 42,
    }


@respx.mock
async def test_candles_page_past_two_thousand(client):
    def candles(request):
        start = int(request.url.params["start"])
        end = int(request.url.params["end"])
        return httpx.Response(200, json={"success": True, "result": [{"time": t} for t in range(start, end, 60)]})

    route = respx.get(f"{TESTNET}/v2/history/candles").mock(side_effect=candles)
    result = await client.get_candles("BTCUSD", "1m", 0, 2500 * 60)
    assert route.call_count == 2
    assert len(result) == 2500
    assert [c["time"] for c in result[:2]] == [0, 60]
    assert "api-key" not in route.calls.last.request.headers


@respx.mock
async def test_products_follow_the_after_cursor(client):
    route = respx.get(f"{TESTNET}/v2/products").mock(
        side_effect=[
            httpx.Response(200, json={"success": True, "result": [{"symbol": "A"}], "meta": {"after": "c1"}}),
            httpx.Response(200, json={"success": True, "result": [{"symbol": "B"}], "meta": {"after": None}}),
        ]
    )
    assert [p["symbol"] for p in await client.get_products()] == ["A", "B"]
    assert route.calls.last.request.url.params["after"] == "c1"


@respx.mock
async def test_public_reads_send_a_user_agent_and_no_key(client):
    route = respx.get(f"{TESTNET}/v2/tickers/BTCUSD").mock(return_value=httpx.Response(200, json={"success": True}))
    await client.get_ticker("BTCUSD")
    headers = route.calls.last.request.headers
    assert headers["User-Agent"] == USER_AGENT
    assert "api-key" not in headers


@respx.mock
async def test_signing_for_production_is_refused_before_any_request():
    route = respx.post("https://api.india.delta.exchange/v2/orders")
    async with DeltaRest("https://api.india.delta.exchange", "key-1", SECRET, client=HTTP) as prod:
        with pytest.raises(ProductionSigningRefused):
            await prod.place_order(ORDER)
    assert route.call_count == 0


async def test_signed_calls_need_keys():
    async with DeltaRest(TESTNET, client=HTTP) as anonymous:
        with pytest.raises(DeltaAuthError):
            await anonymous.place_order(ORDER)


@respx.mock
async def test_heartbeat_bodies_match_the_docs(client):
    create = respx.post(f"{TESTNET}/v2/heartbeat/create").mock(return_value=httpx.Response(200, json={"success": True}))
    ack = respx.post(f"{TESTNET}/v2/heartbeat").mock(return_value=httpx.Response(200, json={"success": True}))
    await client.heartbeat_create("kavach-watch", product_symbols=["BTCUSD"])
    await client.heartbeat_ack("kavach-watch", ttl_ms=15_000)
    assert json.loads(create.calls.last.request.content) == {
        "heartbeat_id": "kavach-watch",
        "impact": "products",
        "default_ttl": 15000,  # Delta answers bad_schema without it (testnet, 16 Dec 2026)
        "config": [{"action": "cancel_orders", "unhealthy_count": 1}],
        "product_symbols": ["BTCUSD"],
    }
    await client.heartbeat_create("kavach-watch", contract_types=["perpetual_futures"], default_ttl_ms=30_000)
    body = json.loads(create.calls.last.request.content)
    assert body["impact"] == "contracts" and body["default_ttl"] == 30000
    assert json.loads(ack.calls.last.request.content) == {"heartbeat_id": "kavach-watch", "ttl": 15000}


@respx.mock
async def test_cancel_all_sends_every_flag(client):
    route = respx.delete(f"{TESTNET}/v2/orders/all").mock(return_value=httpx.Response(200, json={"success": True}))
    await client.cancel_all(product_id=27)
    assert json.loads(route.calls.last.request.content) == {
        "cancel_limit_orders": True,
        "cancel_stop_orders": True,
        "cancel_reduce_only_orders": True,
        "product_id": 27,
    }


@respx.mock
async def test_a_read_only_client_reads_delta_india_and_refuses_writes():
    from kavach.delta.signing import ProductionSigningRefused

    route = respx.get("https://api.india.delta.exchange/v2/wallet/balances").mock(
        return_value=httpx.Response(200, json={"success": True, "result": []})
    )
    orders = respx.post("https://api.india.delta.exchange/v2/orders").mock(return_value=httpx.Response(200))
    async with DeltaRest("https://api.india.delta.exchange", "k", "s", read_only=True) as rest:
        assert rest.result(await rest.get_wallet_balances()) == []
        assert route.calls.last.request.headers["api-key"] == "k"
        with pytest.raises(ProductionSigningRefused):
            await rest.send("POST", "/v2/orders", body={"product_symbol": "BTCUSD", "size": 1, "side": "buy"})
        with pytest.raises(ProductionSigningRefused):
            await rest.send("DELETE", "/v2/orders/all", body={})
    assert not orders.called  # nothing was sent


@respx.mock
async def test_a_normal_client_still_cannot_sign_for_production():
    from kavach.delta.signing import ProductionSigningRefused

    async with DeltaRest("https://api.india.delta.exchange", "k", "s") as rest:
        with pytest.raises(ProductionSigningRefused):
            await rest.send("GET", "/v2/wallet/balances")
