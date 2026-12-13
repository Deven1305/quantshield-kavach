"""Lane cards from the command line.

    uv run python -m kavach.lanes.cli learn --key riya-7f2a                      # offline: learn and print the card
    uv run python -m kavach.lanes.cli show --key riya-7f2a                       # the card on the running server
    uv run python -m kavach.lanes.cli approve --key riya-7f2a --version 2 --code 123456

``show`` and ``approve`` talk to the running server with KAVACH_ADMIN_TOKEN from .env; the code is the owner's current
TOTP. ``learn`` needs no server: it learns from the seeded shadow week and prints the draft card.
"""

from __future__ import annotations

import argparse
from typing import Any

import httpx

from kavach.config import get_settings
from kavach.lanes.card import lane_card
from kavach.lanes.features import compute_features
from kavach.lanes.fitter import fit_lane
from kavach.lanes.store import LaneStore
from kavach.sims.data.shadow_week import fleet_shadow_week, riya_shadow_week
from kavach.sims.principals import DEMO_PRINCIPALS, RIYA_ID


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
    principal = next((p for p in DEMO_PRINCIPALS if p.id == key), None)
    if principal is None:
        raise SystemExit(f"unknown key {key}; demo keys: {', '.join(p.id for p in DEMO_PRINCIPALS)}")
    records = riya_shadow_week() if key == RIYA_ID else fleet_shadow_week().get("fleet-01", [])
    fitted = fit_lane(
        compute_features(records),
        day_loss_cap_inr=cap or principal.lane.day_loss_cap_inr,
        archetype=principal.archetype,
    )
    store = LaneStore()
    seed = store.save_draft(key, principal.lane, source="seed")
    store.approve(key, seed.version, approved_by="seed")
    draft = store.save_draft(key, fitted.lane, source=fitted.source, evidence=fitted.evidence)
    return lane_card(draft, approved=store.approved(key))


def _admin_headers() -> dict[str, str]:
    token = get_settings().kavach_admin_token
    if token is None:
        raise SystemExit("set KAVACH_ADMIN_TOKEN in .env first")
    return {"kavach-admin": token.get_secret_value()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="KAVACH lane cards")
    sub = parser.add_subparsers(dest="command", required=True)
    learn = sub.add_parser("learn", help="learn a lane from the shadow week and print its card (offline)")
    learn.add_argument("--key", required=True)
    learn.add_argument("--cap", type=int, help="the owner's day-loss cap in rupees")
    show = sub.add_parser("show", help="print the card from the running server")
    show.add_argument("--key", required=True)
    show.add_argument("--base-url", default="http://127.0.0.1:8080")
    approve = sub.add_parser("approve", help="approve a draft on the running server with the owner's TOTP")
    approve.add_argument("--key", required=True)
    approve.add_argument("--version", type=int, required=True)
    approve.add_argument("--code", required=True)
    approve.add_argument("--base-url", default="http://127.0.0.1:8080")
    args = parser.parse_args(argv)

    if args.command == "learn":
        print(render(learn_offline(args.key, args.cap)))
        return 0
    with httpx.Client(base_url=args.base_url, headers=_admin_headers(), timeout=15) as client:
        if args.command == "show":
            response = client.get(f"/kavach/lanes/{args.key}/card")
        else:
            response = client.post(
                f"/kavach/lanes/{args.key}/approve", json={"version": args.version, "code": args.code}
            )
    body = response.json()
    if response.status_code != 200:
        print(f"refused ({response.status_code}): {body.get('error')}")
        return 1
    print(render(body))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
