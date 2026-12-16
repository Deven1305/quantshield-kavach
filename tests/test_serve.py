"""The laptop launcher: finding the tunnel and its address, the web app's environment, and the restart limit."""

import json
import socket

from kavach.tools import serve
from kavach.tools.serve import (
    RESTART_LIMIT,
    RESTART_WINDOW,
    Part,
    account_line,
    alerts_line,
    cloudflare_url,
    find_tool,
    link_note,
    pick_tunnel,
    port_in_use,
    tailscale_host,
    web_env,
)


def test_the_funnel_host_comes_from_a_signed_in_tailscale():
    running = {"BackendState": "Running", "Self": {"DNSName": "kavach-laptop.tail1234.ts.net."}}
    assert tailscale_host(json.dumps(running)) == "kavach-laptop.tail1234.ts.net"
    assert tailscale_host(json.dumps({**running, "BackendState": "NeedsLogin"})) is None
    assert tailscale_host("not json") is None
    assert tailscale_host(json.dumps(["odd"])) is None


def test_the_quick_tunnel_address_is_the_last_one_printed():
    log = (
        "INF Requesting new quick Tunnel on trycloudflare.com...\n"
        "INF |  https://first-words-here.trycloudflare.com  |\n"
        "INF |  https://brave-new-link.trycloudflare.com  |\n"
    )
    assert cloudflare_url(log) == "https://brave-new-link.trycloudflare.com"
    assert cloudflare_url("INF Starting tunnel") is None


def test_auto_prefers_tailscale_then_cloudflare():
    def having(*tools):
        return lambda name: f"C:/bin/{name}.exe" if name in tools else None

    assert pick_tunnel("auto", having("tailscale", "cloudflared")) == "tailscale"
    assert pick_tunnel("auto", having("cloudflared")) == "cloudflare"
    assert pick_tunnel("auto", having()) == "none"
    assert pick_tunnel("cloudflare", having()) == "cloudflare"  # asked for by name: the launcher says how to install it


def test_the_web_app_points_at_this_server_and_allows_the_public_host():
    env = web_env({"PATH": "x", "KAVACH_PUBLIC_HOSTS": "old.example"}, api_port=8080, public_hosts=".trycloudflare.com")
    assert env["KAVACH_DASHBOARD_TARGET"] == "http://127.0.0.1:8080" and env["PATH"] == "x"
    assert env["KAVACH_PUBLIC_HOSTS"] == ".trycloudflare.com"  # wins over .env for this run
    assert "KAVACH_PUBLIC_HOSTS" not in web_env({}, api_port=8080, public_hosts=None)


def test_a_part_that_keeps_stopping_is_given_up_on(tmp_path):
    part = Part("server", ["x"], tmp_path, {}, tmp_path / "server.log")
    part.starts.extend([100.0 + n for n in range(RESTART_LIMIT)])
    assert not part.may_restart(110.0)
    assert part.may_restart(100.0 + RESTART_WINDOW + 1)  # the oldest starts have aged out
    assert not part.running()


def test_a_busy_port_is_noticed():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        assert port_in_use(listener.getsockname()[1])


def test_the_public_link_is_only_called_live_once_it_answers():
    link = "https://brave-new-link.trycloudflare.com"
    assert link_note(link, "cloudflare", answers=lambda url: True).startswith("checked")
    assert "did not answer" in link_note(link, "cloudflare", answers=lambda url: False)
    assert "retrying" in link_note(None, "cloudflare", answers=lambda url: True)
    assert link_note(None, "none", answers=lambda url: True) == ""


def test_a_tool_is_found_where_its_installer_put_it(tmp_path, monkeypatch):
    exe = tmp_path / "tailscale.exe"
    exe.write_text("")
    monkeypatch.setitem(serve.INSTALL_PATHS, "tailscale", (str(exe),))
    assert find_tool("tailscale", which=lambda name: None) == str(exe)  # not on PATH yet
    assert find_tool("tailscale", which=lambda name: "C:/bin/tailscale.exe") == "C:/bin/tailscale.exe"
    assert find_tool("nothing-like-this", which=lambda name: None) is None


def test_the_status_block_says_whether_each_add_on_is_on_off_or_failing():
    assert account_line({"available": True, "read_only": True}) == "connected, read-only"
    assert account_line({"available": False, "reason": "set DELTA_READ_API_KEY"}).startswith("not set up (optional")
    refused = account_line(
        {"available": False, "error": "DeltaIPNotWhitelisted", "error_code": "ip_not_whitelisted_for_api_key"}
    )
    assert refused.startswith("REFUSED (ip_not_whitelisted_for_api_key)") and "check_keys" in refused
    assert account_line({}) == "unknown (the server did not say)"
    assert alerts_line({"alerts": {"channel": "console"}}).startswith("this console (Telegram not set up")
    ok = {"alerts": {"channel": "telegram", "telegram": {"ok": True, "bot": "@kv_bot"}}}
    assert alerts_line(ok) == "Telegram @kv_bot and this console"
    failing = {"alerts": {"channel": "telegram", "telegram": {"ok": False, "error": "Unauthorized"}}}
    assert alerts_line(failing).startswith("Telegram NOT ANSWERING: Unauthorized")
