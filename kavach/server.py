"""The KAVACH server: the gateway wired to a venue, the state cache and the dashboard routes.

    uv run uvicorn kavach.server:app --port 8080

KAVACH_VENUE picks where allowed orders go: ``testnet`` signs and forwards to Delta India testnet (needs keys and a
whitelisted Indian IP), ``dryrun`` answers offline and never trades, ``auto`` uses testnet when keys are set and dry run
otherwise. This module is the composition root: later phases add the replay venue, the watcher, the ladder and the
scenarios here, outside the gateway package, so the order path never imports them.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI

from kavach.config import REPO_ROOT, Settings, get_settings
from kavach.delta.rest import DeltaRest
from kavach.gateway.app import create_app
from kavach.gateway.approvals import ApprovalBook
from kavach.gateway.bus import EventBus
from kavach.gateway.decision import DecisionEngine
from kavach.gateway.decision_log import DecisionLog
from kavach.gateway.entities import EntityStore
from kavach.gateway.metrics import GatewayMetrics
from kavach.gateway.service import GatewayService
from kavach.sims.catalog import default_catalog
from kavach.sims.principals import DEMO_PRINCIPALS
from kavach.state.cache import StateCache
from kavach.venue.base import Venue
from kavach.venue.delta_testnet import DeltaTestnetVenue
from kavach.venue.dryrun import DryRunVenue

log = logging.getLogger("kavach.server")

DRYRUN_MARKS = {
    "BTCUSD": Decimal("90000"),
    "ETHUSD": Decimal("3000"),
    "SOLUSD": Decimal("150"),
    "PEPEUSD": Decimal("0.00001"),
}


def choose_venue(settings: Settings) -> Venue:
    has_keys = settings.delta_api_key is not None and settings.delta_api_secret is not None
    mode = settings.kavach_venue
    if mode == "auto":
        mode = "testnet" if has_keys else "dryrun"
    if mode == "testnet":
        if settings.delta_api_key is None or settings.delta_api_secret is None:
            raise RuntimeError("KAVACH_VENUE=testnet needs DELTA_API_KEY and DELTA_API_SECRET in .env")
        rest = DeltaRest(
            settings.delta_base_url,
            settings.delta_api_key.get_secret_value(),
            settings.delta_api_secret.get_secret_value(),
        )
        return DeltaTestnetVenue(rest)
    if mode == "dryrun":
        return DryRunVenue(default_catalog(), marks=DRYRUN_MARKS)
    raise RuntimeError(f"KAVACH_VENUE={mode} is not available in this build yet")


def token_map(settings: Settings) -> dict[str, str]:
    """token -> principal, from KAVACH_CLIENT_KEYS (principal:token pairs)."""
    return {token.get_secret_value(): principal for principal, token in settings.client_tokens().items()}


def db_path(settings: Settings) -> Path:
    path = Path(settings.kavach_db_path)
    return path if path.is_absolute() else REPO_ROOT / path


async def build_service(
    settings: Settings, *, venue: Venue | None = None, db: str | Path | None = None
) -> GatewayService:
    venue = venue or choose_venue(settings)
    products = await venue.load_products()
    return GatewayService(
        store=EntityStore(DEMO_PRINCIPALS, products),
        engine=DecisionEngine(),
        state=StateCache(),
        venue=venue,
        bus=EventBus(),
        decision_log=DecisionLog(db if db is not None else db_path(settings)),
        metrics=GatewayMetrics(),
        approvals=ApprovalBook(),
        tokens=token_map(settings),
        totp_secret=settings.totp_secret.get_secret_value() if settings.totp_secret else None,
    )


def make_lifespan(settings: Settings | None = None, *, db: str | Path | None = None):
    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        resolved = settings or get_settings()
        service = await build_service(resolved, db=db)
        app.state.gateway = service
        app.state.admin_token = resolved.kavach_admin_token.get_secret_value() if resolved.kavach_admin_token else None
        writer = asyncio.create_task(service.decision_log.run())
        log.info(
            "KAVACH ready: venue=%s principals=%d products=%d",
            service.venue.name,
            len(service.store.snapshot().principals),
            len(service.store.snapshot().products),
        )
        try:
            yield
        finally:
            writer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await writer
            service.decision_log.close()
            await service.venue.aclose()

    return lifespan


app = create_app(lifespan=make_lifespan())
