"""Signing must match Delta's scheme byte for byte and must never sign for a non-testnet host."""

import pytest

from kavach.config import PRODUCTION_HOSTS
from kavach.delta.signing import (
    USER_AGENT,
    ProductionSigningRefused,
    encode_body,
    encode_query,
    sign,
    websocket_auth_message,
)

TESTNET = "https://cdn-ind.testnet.deltaex.org"
SECRET = "test-secret"
TS = 1_700_000_000
# Reference digests computed independently with openssl, e.g.
#   printf '%s' 'GET1700000000/v2/orders?product_id=27&state=open' | openssl dgst -sha256 -hmac 'test-secret'
GET_VECTOR = "5a6ec50151b62b37af4cec407e0d26dcce3944b491330db96130a7be4af292ae"
POST_VECTOR = "7d47002097ea34227851857ef6f315014e2f8dd3431cf02c97957d5e408253bb"
WS_VECTOR = "18b3e4c6f67a3678e0e31a655eab20c9795208903e00cf68ab674869d8f39ed3"

ORDER = {
    "product_symbol": "BTCUSD",
    "size": 1,
    "side": "buy",
    "order_type": "limit_order",
    "limit_price": "59000.5",
    "post_only": True,
}


def _sign(method, path, **kw):
    return sign(method, path, base_url=TESTNET, api_key="key-1", api_secret=SECRET, timestamp=TS, **kw)


def test_get_signature_matches_the_reference_vector():
    signed = _sign("get", "/v2/orders", query={"product_id": 27, "state": "open"})
    assert signed.query_string == "?product_id=27&state=open"
    assert signed.headers["signature"] == GET_VECTOR
    assert signed.headers["timestamp"] == "1700000000"


def test_post_signature_covers_the_exact_compact_body():
    signed = _sign("POST", "/v2/orders", body=ORDER)
    assert signed.body == (
        '{"product_symbol":"BTCUSD","size":1,"side":"buy","order_type":"limit_order",'
        '"limit_price":"59000.5","post_only":true}'
    )
    assert signed.headers["signature"] == POST_VECTOR


def test_headers_carry_key_user_agent_and_json_content_type():
    headers = _sign("GET", "/v2/positions").headers
    assert headers["api-key"] == "key-1"
    assert headers["User-Agent"] == USER_AGENT
    assert headers["Content-Type"] == "application/json"


def test_query_string_starts_with_question_mark_and_is_part_of_the_signature():
    with_query = _sign("GET", "/v2/orders", query={"product_id": 27})
    without_query = _sign("GET", "/v2/orders")
    assert with_query.query_string.startswith("?")
    assert without_query.query_string == ""
    assert with_query.headers["signature"] != without_query.headers["signature"]


def test_query_encoding_matches_the_official_client():
    assert encode_query({"contract_types": ["call_options", "put_options"], "post_only": True}) == (
        "?contract_types=call_options%2Cput_options&post_only=true"
    )
    assert encode_query({"a": None}) == ""
    assert encode_query("state=open") == "?state=open"


def test_body_encoding_is_compact_and_empty_for_no_body():
    assert encode_body({"a": 1, "b": "x"}) == '{"a":1,"b":"x"}'
    assert encode_body(None) == ""


@pytest.mark.parametrize("host", sorted(PRODUCTION_HOSTS))
def test_production_hosts_are_refused(host):
    with pytest.raises(ProductionSigningRefused):
        sign("GET", "/v2/orders", base_url=f"https://{host}", api_key="k", api_secret=SECRET)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "https://cdn-ind.testnet.deltaex.org.evil.example",
        "https://cdn-ind.devnet.deltaex.org",
        "",
    ],
)
def test_any_non_testnet_host_is_refused(url):
    with pytest.raises(ProductionSigningRefused):
        sign("GET", "/v2/orders", base_url=url, api_key="k", api_secret=SECRET)


def test_repr_never_shows_signature_or_body():
    signed = _sign("POST", "/v2/orders", body=ORDER)
    text = repr(signed)
    assert POST_VECTOR not in text
    assert "key-1" not in text
    assert "59000.5" not in text


def test_websocket_auth_signs_get_timestamp_live():
    message = websocket_auth_message(
        ws_url="wss://socket-ind.testnet.deltaex.org", api_key="key-1", api_secret=SECRET, timestamp=TS
    )
    assert message["type"] == "key-auth"
    assert message["payload"] == {"api-key": "key-1", "timestamp": "1700000000", "signature": WS_VECTOR}


def test_websocket_auth_refuses_production_socket():
    with pytest.raises(ProductionSigningRefused):
        websocket_auth_message(ws_url="wss://socket.india.delta.exchange", api_key="k", api_secret=SECRET)


READ_HOST = "https://api.india.delta.exchange"


def test_a_read_only_client_may_sign_a_get_to_delta_india():
    signed = sign("GET", "/v2/wallet/balances", base_url=READ_HOST, api_key="k", api_secret=SECRET,
                  read_only_production=True)  # fmt: skip
    assert signed.headers["api-key"] == "k" and len(signed.headers["signature"]) == 64


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_production_refuses_every_write_even_for_a_read_only_client(method):
    with pytest.raises(ProductionSigningRefused):
        sign(method, "/v2/orders", base_url=READ_HOST, api_key="k", api_secret=SECRET, read_only_production=True)


@pytest.mark.parametrize(
    "url",
    [
        "https://api.delta.exchange",  # Delta Global: a different exchange
        "https://api.india.delta.exchange.evil.example",
        "https://socket.india.delta.exchange",
        "https://example.com",
    ],
)
def test_the_read_exception_covers_delta_india_only(url):
    with pytest.raises(ProductionSigningRefused):
        sign("GET", "/v2/wallet/balances", base_url=url, api_key="k", api_secret=SECRET, read_only_production=True)


def test_without_the_read_only_flag_production_stays_refused():
    with pytest.raises(ProductionSigningRefused):
        sign("GET", "/v2/wallet/balances", base_url=READ_HOST, api_key="k", api_secret=SECRET)
