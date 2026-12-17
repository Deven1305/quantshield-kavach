"""The laptop launcher: finding the tunnel and its address, the web app's environment, the restart limit, and the
health watch that restarts hung parts and re-opens a dead tunnel."""

import json
import socket

import httpx
import respx

from kavach.tools import serve
from kavach.tools.serve import (
    RESTART_LIMIT,
    RESTART_WINDOW,
    HealthWatch,
    Part,
    answers,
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


def test_a_hung_server_is_restarted_after_three_failed_checks():
    watch = HealthWatch(failures_to_act=3)
    assert [watch.observe(False, None) for _ in range(3)] == [None, None, "restart"]
    assert watch.local_failures == 0  # it starts counting again after acting
    assert [watch.observe(ok, None) for ok in (False, False, True, False, False)] == [None] * 5  # a blip resets


def test_a_dead_public_link_gets_its_tunnel_reopened_only_while_the_laptop_answers():
    watch = HealthWatch(failures_to_act=3)
    assert [watch.observe(True, False) for _ in range(3)] == [None, None, "reopen"]
    assert [watch.observe(True, None) for _ in range(5)] == [None] * 5  # no public link: nothing to reopen
    assert watch.observe(False, False) is None and watch.observe(False, False) is None
    assert watch.observe(False, False) == "restart"  # the laptop's own copy is down: restart, not reopen


def test_health_checks_run_every_thirty_seconds():
    watch = HealthWatch(every=30.0, last=100.0)
    assert not watch.due(110.0) and watch.due(131.0) and not watch.due(140.0) and watch.due(161.5)


@respx.mock
def test_a_probe_answers_below_500_only():
    respx.get("http://127.0.0.1:4173/kavach/health").mock(side_effect=[httpx.Response(200), httpx.Response(502)])
    respx.get("https://down.example/kavach/health").mock(side_effect=httpx.ConnectError("refused"))
    assert answers("http://127.0.0.1:4173/kavach/health") is True
    assert answers("http://127.0.0.1:4173/kavach/health") is False
    assert answers("https://down.example/kavach/health") is False
