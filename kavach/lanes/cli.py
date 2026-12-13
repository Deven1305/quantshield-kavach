"""Lane cards from the command line.

    uv run python -m kavach.lanes.cli learn --key riya-7f2a                  # offline: learn and print the card
    uv run python -m kavach.lanes.cli show --key riya-7f2a                   # the card on the running server
    uv run python -m kavach.lanes.cli edit --key riya-7f2a --set max_size=100
    uv run python -m kavach.lanes.cli approve --key riya-7f2a --version 3 --code 123456

``show``, ``edit`` and ``approve`` talk to the running server with KAVACH_ADMIN_TOKEN from .env; the code is the
owner's current TOTP. ``learn`` needs no server: it learns from the seeded shadow week and prints the draft card.
"""

from __future__ import annotations

import argparse
from typing import Any

import httpx

from kavach.config import get_settings
from kavach.gateway.entities import Lane
from kavach.lanes.card import lane_card
from kavach.lanes.service import learn_draft
from kavach.lanes.sources import SHADOW_WEEKS
from kavach.lanes.store import LaneStore
from kavach.sims.principals import DEMO_PRINCIPALS

DEFAULT_BASE_URL = "http://127.0.0.1:8080"
_LIST_FIELDS = {"allowed_underlyings", "allowed_kinds", "allowed_order_types", "active_hours_ist"}


def render(card: dict[str, Any]) -> str:
    lines = [f"Lane card for {card['key']}  (v{card['version']}, {card['status']}, {card['source']})"]
    lines += [f"  {item['label']:<20} {item['value']}" for item in card["items"]]
    evidence = card.get("evidence") or {}
    if evidence:
        lines.append("  evidence: " + ", ".join(f"{k}={v}" for k, v in evidence.items()))
    for name, change in (card.get("changes") or {}).items():
        lines.append(f"  change vs approved v{card['approved_version']}: {name} {change['from']} -> {change['to']}")
    return "\n".join(lines)


def learn_offline(key: str, cap: int | None = None) -> dict[str, Any]:
    """The same learning the server does, in memory: seed lane approved as v1, learned draft as v2."""
    principal = next((p for p in DEMO_PRINCIPALS if p.id == key), None)
    if principal is None:
        raise SystemExit(f"unknown key {key}; demo keys: {', '.join(p.id for p in DEMO_PRINCIPALS)}")
    source = SHADOW_WEEKS.get(key)
    lane, origin, evidence = learn_draft(principal, list(source()) if source else [], cap=cap)
    store = LaneStore()
    seed = store.save_draft(key, principal.lane, source="seed")
    store.approve(key, seed.version, approved_by="seed")
    draft = store.save_draft(key, lane, source=origin, evidence=evidence)
    card = lane_card(draft, approved=store.approved(key))
    store.close()
    return card


def parse_assignments(pairs: list[str]) -> dict[str, Any]:
    """``max_size=100``, ``perp_hedge_only=true``, ``allowed_underlyings=BTC,ETH``, ``active_hours_ist=9,10,11``."""
    changes: dict[str, Any] = {}
    for pair in pairs:
        name, sep, raw = pair.partition("=")
        name, raw = name.strip(), raw.strip()
        if not sep or name not in Lane.model_fields:
            raise SystemExit(f"bad --set {pair!r}; fields: {', '.join(Lane.model_fields)}")
        if name in _LIST_FIELDS:
            items = [part.strip() for part in raw.split(",") if part.strip()]
            changes[name] = [int(i) for i in items] if name == "active_hours_ist" else items
        elif name == "perp_hedge_only":
            if raw.lower() not in ("true", "false"):
                raise SystemExit("perp_hedge_only takes true or false")
            changes[name] = raw.lower() == "true"
        else:
            changes[name] = int(raw)
    return changes


def _admin_headers() -> dict[str, str]:
    token = get_settings().kavach_admin_token
    if token is None:
        raise SystemExit("set KAVACH_ADMIN_TOKEN in .env first")
    return {"kavach-admin": token.get_secret_value()}


def _call_server(args: argparse.Namespace) -> httpx.Response:
    with httpx.Client(base_url=args.base_url, headers=_admin_headers(), timeout=15) as client:
        if args.command == "show":
            return client.get(f"/kavach/lanes/{args.key}/card")
        if args.command == "edit":
            return client.post(f"/kavach/lanes/{args.key}/edit", json={"changes": parse_assignments(args.set)})
        return client.post(f"/kavach/lanes/{args.key}/approve", json={"version": args.version, "code": args.code})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="KAVACH lane cards")
    sub = parser.add_subparsers(dest="command", required=True)
    learn = sub.add_parser("learn", help="learn a lane from the shadow week and print its card (offline)")
    learn.add_argument("--key", required=True)
    learn.add_argument("--cap", type=int, help="the owner's day-loss cap in rupees")
    show = sub.add_parser("show", help="print the latest card from the running server")
    edit = sub.add_parser("edit", help="make a draft with changed limits on the running server")
    edit.add_argument("--set", action="append", required=True, metavar="FIELD=VALUE")
    approve = sub.add_parser("approve", help="approve a draft on the running server with the owner's TOTP")
    approve.add_argument("--version", type=int, required=True)
    approve.add_argument("--code", required=True)
    for remote in (show, edit, approve):
        remote.add_argument("--key", required=True)
        remote.add_argument("--base-url", default=DEFAULT_BASE_URL)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "learn":
        print(render(learn_offline(args.key, args.cap)))
        return 0
    if args.command == "edit":
        parse_assignments(args.set)  # refuse a bad --set before touching the network
    response = _call_server(args)
    body = response.json()
    if response.status_code != 200:
        print(f"refused ({response.status_code}): {body.get('error')}")
        return 1
    print(render(body))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
