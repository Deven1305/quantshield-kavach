"""The lane CLI: offline cards with the deck's numbers, field parsing, and the server calls it makes."""

import json

import httpx
import pytest
import respx
from pydantic import SecretStr

from kavach.config import Settings
from kavach.lanes import cli
from kavach.lanes.cli import main, parse_assignments


def test_learn_prints_the_card(capsys):
    assert main(["learn", "--key", "riya-7f2a"]) == 0
    out = capsys.readouterr().out
    assert "Lane card for riya-7f2a  (v2, draft, learned)" in out
    assert "at most 2 lots (200 contracts) per order" in out
    assert "at most 0.30 BTC" in out
    assert "at most 20 orders a minute" in out
    assert "Rs 15,000 (set by the owner)" in out
    assert "max_leverage_x100 1000 -> 625" in out


def test_a_quiet_key_learns_its_template(capsys):
    assert main(["learn", "--key", "agent-01"]) == 0
    assert "(v2, draft, template)" in capsys.readouterr().out


def test_unknown_keys_and_bad_fields_are_refused():
    with pytest.raises(SystemExit, match="unknown key"):
        main(["learn", "--key", "nobody"])
    with pytest.raises(SystemExit, match="bad --set"):
        parse_assignments(["teleport=1"])
    with pytest.raises(SystemExit, match="true or false"):
        parse_assignments(["perp_hedge_only=maybe"])


def test_assignments_parse_into_lane_types():
    changes = parse_assignments(
        ["max_size=100", "perp_hedge_only=false", "allowed_underlyings=BTC, ETH", "active_hours_ist=9,10"]
    )
    assert changes == {
        "max_size": 100,
        "perp_hedge_only": False,
        "allowed_underlyings": ["BTC", "ETH"],
        "active_hours_ist": [9, 10],
    }


@respx.mock
def test_edit_posts_the_changes_with_the_admin_token(monkeypatch, capsys):
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(_env_file=None, kavach_admin_token=SecretStr("adm")))
    card = {"key": "riya-7f2a", "version": 3, "status": "draft", "source": "edit", "items": [], "changes": {}}
    route = respx.post("http://127.0.0.1:8080/kavach/lanes/riya-7f2a/edit").mock(
        return_value=httpx.Response(200, json=card)
    )
    assert main(["edit", "--key", "riya-7f2a", "--set", "max_size=100"]) == 0
    request = route.calls.last.request
    assert request.headers["kavach-admin"] == "adm"
    assert json.loads(request.content) == {"changes": {"max_size": 100}}
    assert "(v3, draft, edit)" in capsys.readouterr().out


@respx.mock
def test_a_refused_approval_exits_non_zero(monkeypatch, capsys):
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(_env_file=None, kavach_admin_token=SecretStr("adm")))
    error = {"success": False, "error": {"code": "TOTP_INVALID", "message": "invalid TOTP code"}}
    respx.post("http://127.0.0.1:8080/kavach/lanes/riya-7f2a/approve").mock(
        return_value=httpx.Response(403, json=error)
    )
    assert main(["approve", "--key", "riya-7f2a", "--version", "2", "--code", "000000"]) == 1
    assert "refused (403)" in capsys.readouterr().out
