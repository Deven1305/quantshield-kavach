"""The configuration must refuse anything but Delta India testnet, and must never leak a secret."""

import pytest
from pydantic import SecretStr, ValidationError

from kavach import config
from kavach.config import PRODUCTION_HOSTS, ProductionHostError, Settings, assert_testnet_url, is_production_host

ENV_NAMES = [name.upper() for name in Settings.model_fields]
FAKE_SECRET = "fake-secret-value-7Qx9"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """Tests never see the developer's shell variables or the real .env file."""
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()


def load() -> Settings:
    return Settings(_env_file=None)


def test_defaults_point_at_testnet():
    settings = load()
    assert settings.delta_env == "testnet"
    assert settings.delta_base_url == "https://cdn-ind.testnet.deltaex.org"
    assert settings.delta_ws_url == "wss://socket-ind.testnet.deltaex.org"
    assert settings.delta_ws_public_url == "wss://socket-ind-pub.testnet.deltaex.org"


@pytest.mark.parametrize("host", sorted(PRODUCTION_HOSTS))
def test_production_rest_host_is_refused(monkeypatch, host):
    monkeypatch.setenv("DELTA_BASE_URL", f"https://{host}")
    with pytest.raises(ValidationError, match="production host"):
        load()


@pytest.mark.parametrize("variable", ["DELTA_WS_URL", "DELTA_WS_PUBLIC_URL"])
@pytest.mark.parametrize("host", sorted(PRODUCTION_HOSTS))
def test_production_websocket_host_is_refused(monkeypatch, variable, host):
    monkeypatch.setenv(variable, f"wss://{host}")
    with pytest.raises(ValidationError, match="production host"):
        load()


@pytest.mark.parametrize("value", ["production", "prod", "mainnet", ""])
def test_delta_env_must_be_testnet(monkeypatch, value):
    monkeypatch.setenv("DELTA_ENV", value or " ")
    with pytest.raises(ValidationError, match="DELTA_ENV must be 'testnet'"):
        load()


def test_delta_env_is_normalized(monkeypatch):
    monkeypatch.setenv("DELTA_ENV", " TestNet ")
    assert load().delta_env == "testnet"


@pytest.mark.parametrize(
    ("variable", "url"),
    [
        ("DELTA_BASE_URL", "http://cdn-ind.testnet.deltaex.org"),
        ("DELTA_BASE_URL", "wss://cdn-ind.testnet.deltaex.org"),
        ("DELTA_WS_URL", "ws://socket-ind.testnet.deltaex.org"),
        ("DELTA_WS_PUBLIC_URL", "https://socket-ind-pub.testnet.deltaex.org"),
    ],
)
def test_wrong_scheme_is_refused(monkeypatch, variable, url):
    monkeypatch.setenv(variable, url)
    with pytest.raises(ValidationError, match="expected a"):
        load()


@pytest.mark.parametrize(
    "url",
    [
        "https://cdn-ind.testnet.deltaex.org.evil.example",
        "https://evil.example/cdn-ind.testnet.deltaex.org",
        "https://evil.example#.testnet.deltaex.org",
        "https://testnet.deltaex.org",
        "https://cdn-ind.testnet.deltaex.org.",
        "https://user:pass@cdn-ind.testnet.deltaex.org",
        "https://",
    ],
)
def test_look_alike_and_malformed_urls_are_refused(url):
    with pytest.raises(ValueError):
        assert_testnet_url(url, scheme="https")


@pytest.mark.parametrize(
    ("url", "scheme"),
    [
        ("https://cdn-ind.testnet.deltaex.org", "https"),
        ("https://cdn-ind.testnet.deltaex.org:443/v2", "https"),
        ("wss://socket-ind.testnet.deltaex.org", "wss"),
        ("wss://socket-ind-pub.testnet.deltaex.org", "wss"),
    ],
)
def test_testnet_urls_pass_unchanged(url, scheme):
    assert assert_testnet_url(url, scheme=scheme) == url


def test_production_host_error_is_specific():
    with pytest.raises(ProductionHostError):
        assert_testnet_url("https://API.India.Delta.Exchange", scheme="https")


def test_is_production_host_ignores_case_and_trailing_dot():
    assert is_production_host("API.India.Delta.Exchange.")
    assert not is_production_host("cdn-ind.testnet.deltaex.org")


def test_secrets_never_appear_in_repr(monkeypatch):
    monkeypatch.setenv("DELTA_API_SECRET", FAKE_SECRET)
    monkeypatch.setenv("TOTP_SECRET", FAKE_SECRET)
    settings = load()
    assert FAKE_SECRET not in repr(settings)
    assert FAKE_SECRET not in str(settings)
    assert settings.delta_api_secret.get_secret_value() == FAKE_SECRET


def test_validation_errors_do_not_echo_input_values(monkeypatch):
    monkeypatch.setenv("REPLAY_SPEED", f"not-a-number-{FAKE_SECRET}")
    with pytest.raises(ValidationError) as excinfo:
        load()
    assert FAKE_SECRET not in str(excinfo.value)


def test_empty_values_count_as_unset(monkeypatch):
    monkeypatch.setenv("DELTA_API_KEY", "")
    assert load().delta_api_key is None


def test_dotenv_file_is_parsed_like_the_template(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "DELTA_ENV=testnet\nDELTA_API_KEY=\nFORECASTER=ewma   # toto | ewma\nSOMETHING_NOT_IN_SETTINGS=1\n",
        encoding="utf-8",
    )
    settings = Settings(_env_file=env_file)
    assert settings.forecaster == "ewma"
    assert settings.delta_api_key is None


def test_dotenv_file_cannot_point_signing_at_production(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("DELTA_BASE_URL=https://api.india.delta.exchange\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="production host"):
        Settings(_env_file=env_file)


def test_client_tokens_are_parsed(monkeypatch):
    monkeypatch.setenv("KAVACH_CLIENT_KEYS", "riya-7f2a:token-1, agent-01 : token-2")
    tokens = load().client_tokens()
    assert {name: token.get_secret_value() for name, token in tokens.items()} == {
        "riya-7f2a": "token-1",
        "agent-01": "token-2",
    }
    assert all(isinstance(token, SecretStr) for token in tokens.values())


def test_client_tokens_absent_means_no_clients():
    assert load().client_tokens() == {}


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (f"riya-7f2a:token-1,{FAKE_SECRET}", "entry 2 is not in the form"),
        (f"riya-7f2a:{FAKE_SECRET},riya-7f2a:other", "entry 2 repeats"),
        (f":{FAKE_SECRET}", "entry 1 is not in the form"),
    ],
)
def test_bad_client_tokens_never_echo_secrets(monkeypatch, raw, message):
    monkeypatch.setenv("KAVACH_CLIENT_KEYS", raw)
    settings = load()
    with pytest.raises(ValueError, match=message) as excinfo:
        settings.client_tokens()
    assert FAKE_SECRET not in str(excinfo.value)


def test_get_settings_loads_once():
    assert config.get_settings() is config.get_settings()


def test_get_settings_refuses_production(monkeypatch):
    monkeypatch.setenv("DELTA_WS_URL", "wss://socket.india.delta.exchange")
    with pytest.raises(ValidationError, match="production host"):
        config.get_settings()


@pytest.mark.parametrize("alpha", ["0", "0.5", "-0.01", "1"])
def test_watch_alpha_must_be_a_small_probability(monkeypatch, alpha):
    monkeypatch.setenv("KAVACH_WATCH_ALPHA", alpha)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_watch_defaults():
    settings = Settings(_env_file=None)
    assert (settings.kavach_watch_alpha, settings.kavach_watch_method) == (0.001, "w1acas")


@pytest.mark.parametrize("url", ["https://api.india.delta.exchange", "https://cdn-ind.testnet.deltaex.org"])
def test_the_read_url_is_delta_india_or_its_testnet(url):
    assert Settings(_env_file=None, delta_read_base_url=url).delta_read_base_url == url


@pytest.mark.parametrize(
    "url",
    [
        "https://api.delta.exchange",
        "http://api.india.delta.exchange",
        "https://api.india.delta.exchange:8443",
        "https://api.india.delta.exchange.evil.example",
    ],
)
def test_any_other_read_url_is_refused(url):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, delta_read_base_url=url)
