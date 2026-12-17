"""Serve KAVACH from this machine as the live link: the API server, the web app and a tunnel, in one command.

    uv run python -m kavach.tools.serve                      # Tailscale Funnel, else Cloudflare, else local only
    uv run python -m kavach.tools.serve --tunnel cloudflare  # or tailscale, or none

It checks .env, builds the web app, starts the server (127.0.0.1:8080) and the web app (127.0.0.1:4173), opens the
tunnel and prints the public link. While it runs it keeps the computer awake, restarts any part that stops, and on
Windows every part ends with it, however it ends. Every 30 s it also asks the web app and the public link whether they
answer: a server or web app that hangs without stopping is restarted, and a public link that stops answering gets its
tunnel re-opened (``HealthWatch``). Logs go to data/logs/. Stop it with Ctrl+C.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from kavach.config import REPO_ROOT
from kavach.tools import check_env

API_PORT = 8080
WEB_PORT = 4173
DASHBOARD = REPO_ROOT / "dashboard"
LOG_DIR = REPO_ROOT / "data" / "logs"
CLOUDFLARE_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
RESTART_LIMIT = 5  # starts of one part within RESTART_WINDOW seconds before the launcher gives up on it
RESTART_WINDOW = 300.0
HEALTH_EVERY_SECONDS = 30.0  # how often the launcher asks the web app and the public link whether they answer
HEALTH_FAILURES = 3  # failed checks in a row before it acts
TUNNELS = ("auto", "tailscale", "cloudflare", "none")


def tailscale_host(status_json: str) -> str | None:
    """This machine's Funnel host from `tailscale status --json`, if Tailscale is running and signed in."""
    try:
        status = json.loads(status_json)
    except ValueError:
        return None
    if not isinstance(status, dict) or status.get("BackendState") != "Running":
        return None
    name = str((status.get("Self") or {}).get("DNSName") or "")
    return name.rstrip(".") or None


def cloudflare_url(text: str) -> str | None:
    """The quick tunnel's address, the last one cloudflared printed."""
    found = CLOUDFLARE_URL.findall(text)
    return found[-1] if found else None


# Where the Windows installers put the tunnel tools: a terminal opened before the install has no PATH entry for them.
INSTALL_PATHS = {
    "tailscale": (r"C:\Program Files\Tailscale\tailscale.exe",),
    "cloudflared": (
        r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
        r"C:\Program Files\cloudflared\cloudflared.exe",
    ),
}


def find_tool(name: str, which: Callable[[str], str | None] = shutil.which) -> str | None:
    """The tool on PATH, or where its Windows installer puts it."""
    found = which(name)
    if found:
        return found
    return next((path for path in INSTALL_PATHS.get(name, ()) if Path(path).exists()), None)


def pick_tunnel(choice: str, which: Callable[[str], str | None] = find_tool) -> str:
    if choice != "auto":
        return choice
    if which("tailscale"):
        return "tailscale"
    return "cloudflare" if which("cloudflared") else "none"


def web_env(base: Mapping[str, str], *, api_port: int, public_hosts: str | None) -> dict[str, str]:
    """The web app's environment: its proxy points at this server, and the public host is allowed. Vite lets the
    process environment win over .env, so this overrides what .env says for this run only."""
    env = dict(base)
    env["KAVACH_DASHBOARD_TARGET"] = f"http://127.0.0.1:{api_port}"
    if public_hosts:
        env["KAVACH_PUBLIC_HOSTS"] = public_hosts
    return env


def port_in_use(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


@dataclass
class Part:
    """One supervised process. Its output goes to its log; it is restarted when it stops, within limits."""

    name: str
    command: list[str]
    cwd: Path
    env: dict[str, str]
    log: Path
    process: subprocess.Popen[bytes] | None = None
    starts: deque[float] = field(default_factory=deque)

    def start(self, now: float) -> int:
        """Start it and return where its log stood, so a caller can read only what this run writes."""
        self.starts.append(now)
        offset = self.log.stat().st_size if self.log.exists() else 0
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0  # Ctrl+C is ours to pass on
        with self.log.open("ab") as out:
            self.process = subprocess.Popen(  # noqa: S603 - our own fixed commands, no shell
                self.command, cwd=self.cwd, env=self.env, stdout=out, stderr=subprocess.STDOUT, creationflags=flags
            )
        return offset

    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def may_restart(self, now: float) -> bool:
        while self.starts and now - self.starts[0] > RESTART_WINDOW:
            self.starts.popleft()
        return len(self.starts) < RESTART_LIMIT

    def stop(self) -> None:
        if self.process is None or self.process.poll() is not None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()


def stop_children_with_me() -> None:
    """On Windows, put this process in a job that ends every child when it ends, however it ends (Ctrl+C, a closed
    window, a crash), so no server is left running without the launcher."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in ("r", "w", "o", "rb", "wb", "ob")]

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimits),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel32.CreateJobObjectW(None, None)
    limits = ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))  # extended limit info
    kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess())
    # the handle stays open until this process ends; then the job ends every process still in it


def keep_awake() -> None:
    """Ask Windows not to sleep while this runs (the display may still turn off). Nothing is changed in settings."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED


def wait_until_up(url: str, seconds: float, *, timeout: float = 2) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=timeout).status_code < 500:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(1)
    return False


def wait_for_cloudflare_url(log: Path, offset: int, seconds: float = 45) -> str | None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if log.exists():
            with log.open("rb") as handle:
                handle.seek(offset)
                url = cloudflare_url(handle.read().decode("utf-8", "replace"))
            if url:
                return url
        time.sleep(1)
    return None


def public_ip() -> str | None:
    """This machine's public IP, the one to whitelist on the Delta keys."""
    try:
        return httpx.get("https://api.ipify.org", timeout=4).text.strip() or None
    except httpx.HTTPError:
        return None


def build_web(node: str) -> int:
    if not (DASHBOARD / "node_modules").exists():
        npm = shutil.which("npm")
        if npm is None or subprocess.run([npm, "install"], cwd=DASHBOARD, check=False).returncode != 0:  # noqa: S603
            print("Could not install the web app's packages: run `npm install` in dashboard/ and try again.")
            return 1
    print("Building the web app ...")
    for step in (["node_modules/typescript/bin/tsc", "--noEmit"], ["node_modules/vite/bin/vite.js", "build"]):
        if subprocess.run([node, *step], cwd=DASHBOARD, check=False, capture_output=True).returncode != 0:  # noqa: S603
            print(f"The web app did not build: run `npm run build` in dashboard/ to see why ({step[0]}).")
            return 1
    return 0


@dataclass
class HealthWatch:
    """What to do about parts that hang rather than stop. Each check asks the web app for /kavach/health through its
    proxy (so the server must answer too) and, when there is one, the public link. HEALTH_FAILURES local failures in a
    row mean "restart" (the server and the web app); as many public failures while the laptop's own copy answers mean
    "reopen" (the tunnel). A single slow answer never triggers anything."""

    every: float = HEALTH_EVERY_SECONDS
    failures_to_act: int = HEALTH_FAILURES
    local_failures: int = 0
    public_failures: int = 0
    last: float = 0.0

    def due(self, now: float) -> bool:
        if now - self.last < self.every:
            return False
        self.last = now
        return True

    def observe(self, local_ok: bool, public_ok: bool | None) -> str | None:
        """Record one check (``public_ok`` None: no public link to check) and return "restart", "reopen" or None."""
        self.local_failures = 0 if local_ok else self.local_failures + 1
        self.public_failures = 0 if public_ok is None or public_ok else self.public_failures + 1
        if self.local_failures >= self.failures_to_act:
            self.local_failures = self.public_failures = 0
            return "restart"
        if local_ok and self.public_failures >= self.failures_to_act:
            self.public_failures = 0
            return "reopen"
        return None


def answers(url: str, *, timeout: float = 5) -> bool:
    """One health probe: True when the URL answers below HTTP 500 within ``timeout`` seconds."""
    try:
        return httpx.get(url, timeout=timeout).status_code < 500
    except httpx.HTTPError:
        return False


def open_funnel(tailscale: str, port: int) -> bool:
    print("Opening Tailscale Funnel (the first time, it may ask you to allow Funnel in your browser) ...")
    try:
        done = subprocess.run([tailscale, "funnel", "--bg", str(port)], check=False, timeout=180)  # noqa: S603
    except subprocess.TimeoutExpired:
        return False
    return done.returncode == 0


def link_answers(link: str, seconds: float = 60) -> bool:
    """Whether the public link reaches this server from the internet. A tunnel can hand out an address that does not
    work (Cloudflare answers 530 when no live tunnel is behind a name), so the launcher checks before saying it is
    live."""
    return wait_until_up(f"{link}/kavach/health", seconds, timeout=5)


def link_note(link: str | None, tunnel: str, answers: Callable[[str], bool] = link_answers) -> str:
    """What to say next to the public link, after trying it from the internet."""
    if tunnel == "none":
        return ""
    if link is None:
        return "not open yet: the tunnel is retrying. Watch for 'NEW public link' below."
    if answers(link):
        return "checked: it answers from the internet."
    return (
        "it did not answer from here within a minute. New names can take a minute to appear, so try it on a phone on "
        "mobile data. Cloudflare's quick tunnels have no uptime guarantee: if it stays down, restart this, or use "
        "Tailscale Funnel (--tunnel tailscale)."
    )


def _get(url: str) -> dict[str, Any]:
    try:
        reply = httpx.get(url, timeout=15).json()
    except (httpx.HTTPError, ValueError):
        return {}
    return reply if isinstance(reply, dict) else {}


def print_ready(link: str | None, web_port: int, note: str = "") -> None:
    status = _get(f"http://127.0.0.1:{web_port}/kavach/console/status")
    ip = public_ip()
    print("\n" + "=" * 72)
    print("KAVACH is running.")
    shown = link or ("(waiting for the tunnel)" if note else "(none: local only)")
    print(f"  Public link     {shown}")
    if note:
        print(f"                  {note}")
    print(f"  This machine    http://127.0.0.1:{web_port}")
    print(f"  Venue           {status.get('venue', '?')}  ({(status.get('prices') or {}).get('source', 'prices ?')})")
    print("  Alerts          on the console (Alerts & approvals)")
    print(f"  Public IP       {ip or '?'}  (whitelist it on your Delta API keys)")
    print("  The computer stays awake while this runs. Press Ctrl+C to stop.")
    print("=" * 72 + "\n", flush=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve KAVACH from this machine as the live link.")
    parser.add_argument("--tunnel", choices=TUNNELS, default="auto")
    parser.add_argument("--skip-build", action="store_true", help="serve the web app as last built")
    args = parser.parse_args(argv)

    if check_env.main() != 0:
        print("\nFix .env first: `uv run python -m kavach.tools.setup_env`, then paste your Delta keys.")
        return 1
    busy = [port for port in (API_PORT, WEB_PORT) if port_in_use(port)]
    if busy:
        print(f"\nPort {busy[0]} is already in use: is KAVACH already running? Stop it first.")
        return 1
    node = shutil.which("node")
    if node is None:
        print("\nNode.js 20.19 or newer is needed for the web app: https://nodejs.org")
        return 1
    stop_children_with_me()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if not args.skip_build and build_web(node) != 0:
        return 1

    tunnel = pick_tunnel(args.tunnel)
    tailscale = find_tool("tailscale")
    host = None
    if tunnel == "tailscale" and tailscale is None:
        print("Tailscale is not installed: get it from tailscale.com/download, or use --tunnel cloudflare.")
        return 1
    if tunnel == "tailscale":
        status = subprocess.run([tailscale or "tailscale", "status", "--json"], capture_output=True, text=True)  # noqa: S603
        host = tailscale_host(status.stdout)
        if host is None:
            print("Tailscale is not signed in: run `tailscale up` once, then start this again.")
            return 1
    if tunnel == "cloudflare" and find_tool("cloudflared") is None:
        print("cloudflared is not installed: `winget install --id Cloudflare.cloudflared`, or use --tunnel tailscale.")
        return 1
    public_hosts = host if tunnel == "tailscale" else ".trycloudflare.com" if tunnel == "cloudflare" else None

    environment = dict(os.environ)
    parts = [
        Part(
            "server",
            [sys.executable, "-m", "uvicorn", "kavach.server:app", "--host", "127.0.0.1", "--port", str(API_PORT)],
            REPO_ROOT,
            environment,
            LOG_DIR / "server.log",
        ),
        Part(
            "web app",
            [node, "node_modules/vite/bin/vite.js", "preview", "--host", "127.0.0.1", "--port", str(WEB_PORT)],
            DASHBOARD,
            web_env(environment, api_port=API_PORT, public_hosts=public_hosts),
            LOG_DIR / "web.log",
        ),
    ]
    if tunnel == "cloudflare":
        cloudflared = find_tool("cloudflared") or "cloudflared"
        command = [cloudflared, "tunnel", "--url", f"http://127.0.0.1:{WEB_PORT}"]
        parts.append(Part("tunnel", command, REPO_ROOT, environment, LOG_DIR / "tunnel.log"))

    link = None
    try:
        offsets = {part.name: part.start(time.monotonic()) for part in parts}
        print("Starting the server and the web app ...")
        if not wait_until_up(f"http://127.0.0.1:{API_PORT}/kavach/health", 90):
            print(f"The server did not start: see {parts[0].log}")
            return 1
        if not wait_until_up(f"http://127.0.0.1:{WEB_PORT}/", 60):
            print(f"The web app did not start: see {parts[1].log}")
            return 1
        if tunnel == "tailscale" and tailscale and open_funnel(tailscale, WEB_PORT):
            link = f"https://{host}"
        elif tunnel == "tailscale":
            print("Funnel did not open: run `tailscale funnel --bg 4173` to see why. Serving locally for now.")
        if tunnel == "cloudflare":
            link = wait_for_cloudflare_url(LOG_DIR / "tunnel.log", offsets["tunnel"])
            if link is None:
                print(f"The tunnel gave no address yet: see {LOG_DIR / 'tunnel.log'}")
        keep_awake()
        if link:
            print("Checking the public link from the internet ...", flush=True)
        print_ready(link, WEB_PORT, link_note(link, tunnel))
        health = HealthWatch(last=time.monotonic())
        while True:
            time.sleep(2)
            if health.due(time.monotonic()):
                local_ok = answers(f"http://127.0.0.1:{WEB_PORT}/kavach/health")
                public_ok = answers(f"{link}/kavach/health", timeout=10) if link else None
                action = health.observe(local_ok, public_ok)
                if action == "restart":
                    print("The server or the web app stopped answering; restarting both.", flush=True)
                    for part in parts[:2]:
                        part.stop()
                        part.start(time.monotonic())
                    if not wait_until_up(f"http://127.0.0.1:{API_PORT}/kavach/health", 90):
                        print(f"The server did not come back yet: see {parts[0].log}", flush=True)
                elif action == "reopen" and tunnel == "tailscale" and tailscale:
                    print("The public link stopped answering; re-opening Tailscale Funnel.", flush=True)
                    if not open_funnel(tailscale, WEB_PORT):
                        print("Funnel did not re-open: run `tailscale funnel --bg 4173` to see why.", flush=True)
                elif action == "reopen" and tunnel == "cloudflare":
                    print("The public link stopped answering; restarting the tunnel.", flush=True)
                    parts[-1].stop()  # the loop below starts it again and prints the new address
            for part in parts:
                if part.running():
                    continue
                if not part.may_restart(time.monotonic()):
                    print(f"The {part.name} keeps stopping; giving up. See {part.log}")
                    return 1
                print(f"The {part.name} stopped; restarting it (log: {part.log}).", flush=True)
                offset = part.start(time.monotonic())
                if part.name == "tunnel":
                    link = wait_for_cloudflare_url(part.log, offset)
                    if link:
                        print(f"NEW public link (the old one no longer works): {link}", flush=True)
                        print(f"  {link_note(link, tunnel)}", flush=True)
                    else:
                        print(f"The tunnel gave no address: see {part.log}", flush=True)
    except KeyboardInterrupt:
        print("\nStopping KAVACH ...")
    finally:
        for part in reversed(parts):
            part.stop()
        if tunnel == "tailscale" and tailscale and link:
            subprocess.run([tailscale, "funnel", "reset"], check=False, capture_output=True)  # noqa: S603
    return 0


if __name__ == "__main__":
    sys.exit(main())
