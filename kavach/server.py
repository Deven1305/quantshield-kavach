"""The KAVACH server: the gateway wired to a venue, the state cache and the dashboard routes.

    uv run uvicorn kavach.server:app --port 8080

KAVACH_VENUE picks where allowed orders go: ``testnet`` signs and forwards to Delta India testnet (needs keys and a
whitelisted Indian IP), ``paper`` fills a simulated account on Delta India's live public prices (no keys), ``dryrun``
answers offline and never trades, ``auto`` uses testnet when keys are set and dry run otherwise.

This module is the composition root: the replay venue, the watcher, the ladder, the scenarios and the console are
wired here, outside the gateway package, so the order path never imports them.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Callable, Iterable
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from kavach.actions.api import create_actions_router
from kavach.actions.engine import ActionEngine
from kavach.actions.flatten import Flattener
from kavach.actions.heartbeat import HeartbeatKeeper
from kavach.actions.log import ActionLog
from kavach.actions.runner import LadderRunner, build_ladder
from kavach.actions.throttle import ThrottleBook
from kavach.alerts.api import create_alerts_router
from kavach.alerts.dispatcher import AlertDispatcher
from kavach.alerts.telegram import ConsoleNotifier, TelegramNotifier
from kavach.config import REPO_ROOT, Settings, get_settings
from kavach.console.account import TestnetAccount
from kavach.console.api import create_console_router
from kavach.delta.rest import DeltaRest
from kavach.delta.ws import DeltaWS
from kavach.gateway.app import create_app
from kavach.gateway.approvals import ApprovalBook
from kavach.gateway.bus import EventBus
from kavach.gateway.decision import DecisionEngine
from kavach.gateway.decision_log import DecisionLog
from kavach.gateway.entities import EntityStore
from kavach.gateway.metrics import GatewayMetrics
from kavach.gateway.service import GatewayService
from kavach.herd.patterns import HerdRadar, herd_hook
from kavach.lanes.api import create_lane_router
from kavach.lanes.service import LaneService, bootstrap_lanes
from kavach.lanes.sources import SHADOW_WEEKS
from kavach.lanes.store import LaneStore
from kavach.sims.catalog import default_catalog
from kavach.sims.principals import AGENT_ID, DEMO_PRINCIPALS, RIYA_ID
from kavach.sims.scenarios.api import ScenarioRunner, create_scenario_router
from kavach.state.cache import StateCache
from kavach.state.feed import DeltaStateFeed, market_symbols
from kavach.venue.base import Venue
from kavach.venue.delta_testnet import DeltaTestnetVenue
from kavach.venue.dryrun import DryRunVenue
from kavach.venue.live_market import PRODUCTION_SOURCE, TESTNET_SOURCE, LiveMarket
from kavach.venue.paper import PaperVenue, drive_paper, feed_live_state
from kavach.venue.replay import ReplayVenue
from kavach.venue.replay_driver import REPLAY_START, ReplayClock, build_replay_venue, drive, owner_fills
from kavach.watch.api import create_watch_router
from kavach.watch.forecast import build_forecaster
from kavach.watch.log import WatchLog
from kavach.watch.run import WatchConfig, Watcher

log = logging.getLogger("kavach.server")

STATE_PUBLISH_SECONDS = 1.0
MARKET_PUBLISH_SECONDS = 2.0
# Paper prices come from REST polls every 1.5 s, not a socket: allow a few missed polls before the gate fails safe.
PAPER_STALE_SECONDS = 8.0

DRYRUN_MARKS = {
    "BTCUSD": Decimal("90000"),
    "ETHUSD": Decimal("3000"),
    "SOLUSD": Decimal("150"),
    "PEPEUSD": Decimal("0.00001"),
}


def choose_venue(settings: Settings, *, clock: Callable[[], float] | None = None) -> Venue:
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
    if mode == "paper":
        # Unsigned public reads of production market data only (rule 1): this client has no keys to sign with.
        return PaperVenue(LiveMarket(DeltaRest(settings.public_data_base_url), source=PRODUCTION_SOURCE))
    if mode == "dryrun":
        return DryRunVenue(default_catalog(), marks=DRYRUN_MARKS)
    if mode == "replay":
        return build_replay_venue(clock or ReplayClock(speed=settings.replay_speed))
    raise RuntimeError(f"KAVACH_VENUE={mode} is not available")


def token_map(settings: Settings) -> dict[str, str]:
    """token -> principal, from KAVACH_CLIENT_KEYS (principal:token pairs)."""
    return {token.get_secret_value(): principal for principal, token in settings.client_tokens().items()}


def db_path(settings: Settings) -> Path:
    path = Path(settings.kavach_db_path)
    return path if path.is_absolute() else REPO_ROOT / path


async def build_service(
    settings: Settings,
    *,
    venue: Venue | None = None,
    db: str | Path | None = None,
    lane_store: LaneStore | None = None,
    throttles: ThrottleBook | None = None,
    clock: Callable[[], float] = time.time,
) -> GatewayService:
    venue = venue or choose_venue(settings, clock=clock)
    products = await venue.load_products()
    principals = bootstrap_lanes(lane_store, DEMO_PRINCIPALS) if lane_store is not None else list(DEMO_PRINCIPALS)
    store = EntityStore(principals, products)
    return GatewayService(
        store=store,
        engine=DecisionEngine(),
        state=build_state(settings, store, venue, clock=clock),
        venue=venue,
        bus=EventBus(history=20_000, clock=clock),  # watch events arrive every second per key: keep minutes of them
        decision_log=DecisionLog(db if db is not None else db_path(settings)),
        metrics=GatewayMetrics(),
        approvals=ApprovalBook(),
        tokens=token_map(settings),
        throttle=throttles.exceeded if throttles is not None else None,
        totp_secret=settings.totp_secret.get_secret_value() if settings.totp_secret else None,
        collar_bps=settings.kavach_price_collar_bps,
        clock=clock,
    )


def build_state(
    settings: Settings, store: EntityStore, venue: Venue, *, clock: Callable[[], float] = time.time
) -> StateCache:
    """A live, paper or replayed venue must keep the state fresh; the offline dry run has no feed, so staleness does
    not apply. On the replay the stale limit is in replayed seconds, so it scales with the speed; paper prices come
    from polls, so their limit allows a few missed polls."""
    paper = isinstance(venue, PaperVenue)
    replay = isinstance(venue, ReplayVenue) and not paper
    stale_after = settings.kavach_stale_after_seconds * (settings.replay_speed if replay else 1)
    return StateCache(
        clock=clock,
        product_lookup=store.product,
        inr_per_usd=Decimal(str(settings.inr_per_usd)),
        stale_after=max(stale_after, PAPER_STALE_SECONDS) if paper else stale_after,
        require_feed=isinstance(venue, DeltaTestnetVenue | ReplayVenue),
    )


def state_event(service: GatewayService) -> dict[str, Any]:
    """One event for all principals (not one each), so a 50-key fleet does not flood the dashboard's history."""
    return {"principals": [service.state.snapshot(p).summary() for p in service.store.snapshot().principals]}


def metrics_event(service: GatewayService) -> dict[str, Any]:
    """Timings and counters, and on testnet the Delta weight budget left in this 5-minute window (as KAVACH counts
    it: every signed call goes through the limiter) for the ribbon."""
    data = service.metrics.summary()
    if isinstance(service.venue, DeltaTestnetVenue):
        limiter = service.venue.rest.limiter
        data["rate_limit"] = {"remaining": limiter.remaining, "budget": limiter.budget}
    return data


async def publish_state(service: GatewayService, interval: float = STATE_PUBLISH_SECONDS) -> None:
    while True:
        await asyncio.sleep(interval)
        service.bus.publish("state", state_event(service))
        service.bus.publish("metrics", metrics_event(service))


async def publish_market(market: LiveMarket, service: GatewayService, interval: float = MARKET_PUBLISH_SECONDS) -> None:
    """The console's watchlist, every couple of seconds (the gate reads its marks from the state cache, not this)."""
    while True:
        await asyncio.sleep(interval)
        service.bus.publish("market", market.snapshot())


def build_market(settings: Settings, service: GatewayService) -> LiveMarket | None:
    """Live prices for the console (and, on paper, for the gate). On paper the venue's own feed; on testnet a
    display-only feed of testnet's public tickers (the gate follows the testnet sockets); none offline or on the replay.
    """
    venue = service.venue
    if isinstance(venue, PaperVenue):
        market = venue.live
        market.listeners.append(lambda quotes: feed_live_state(service.state, quotes))
        return market
    if isinstance(venue, DeltaTestnetVenue):
        return LiveMarket(DeltaRest(settings.delta_base_url), source=TESTNET_SOURCE)  # perpetuals and the BTC chain
    return None


def build_live_account(settings: Settings, service: GatewayService) -> TestnetAccount | None:
    """The trader's real Delta India account, read (never traded) with a read-only key, when one is in .env."""
    if settings.delta_read_api_key is None or settings.delta_read_api_secret is None:
        return None
    rest = DeltaRest(
        settings.delta_read_base_url,
        settings.delta_read_api_key.get_secret_value(),
        settings.delta_read_api_secret.get_secret_value(),
        read_only=True,
    )
    return TestnetAccount(rest, service.state, name="delta-india")


async def prime_market(market: LiveMarket | None) -> None:
    """One poll before serving, so the first orders are not refused for want of a price."""
    if market is None:
        return
    try:
        await market.refresh_perps()
    except Exception as exc:  # the polls retry; until then risk-increasing orders fail safe
        log.warning("live prices not loaded at start-up: %s", type(exc).__name__)


def start_testnet_feed(settings: Settings, service: GatewayService) -> list[asyncio.Task[None]]:
    """Seed positions and open orders from REST, then follow the private and public sockets."""
    venue = service.venue
    if not isinstance(venue, DeltaTestnetVenue) or settings.delta_api_key is None or settings.delta_api_secret is None:
        return []
    underlyings = sorted({u for p in service.store.snapshot().principals.values() for u in p.lane.allowed_underlyings})
    marks, tickers = market_symbols(service.store.snapshot().products.values(), underlyings)
    private = DeltaWS(
        settings.delta_ws_url,
        api_key=settings.delta_api_key.get_secret_value(),
        api_secret=settings.delta_api_secret.get_secret_value(),
    )
    private.subscribe("orders", ["all"])
    private.subscribe("v2/user_trades", ["all"])
    public = DeltaWS(settings.delta_ws_public_url)
    public.subscribe("mark_price", marks)
    public.subscribe("ticker", tickers)
    feed = DeltaStateFeed(service.state, default_principal=RIYA_ID)

    async def run() -> None:
        seeded = await feed.seed(venue.rest)
        log.info("state seeded with %d positions; following %d tickers", seeded, len(tickers))
        await feed.run(private, public)

    return [asyncio.create_task(run())]


def build_heartbeat(service: GatewayService, watcher: Watcher) -> HeartbeatKeeper | None:
    """Delta's dead man's switch, on the testnet venue only (the dry run has no exchange to cancel orders)."""
    venue = service.venue
    if not isinstance(venue, DeltaTestnetVenue):
        return None
    return HeartbeatKeeper(venue.rest, healthy=watcher.healthy)


async def observe_herd(radar: HerdRadar, *, speed: float = 1.0) -> None:
    """The herd radar samples every key's book every ``radar.every`` seconds (replayed seconds on the replay)."""
    while True:
        radar.observe()
        await asyncio.sleep(radar.every / speed)


ALERT_NAMES = {RIYA_ID: "Riya"}


def build_notifier(settings: Settings) -> ConsoleNotifier | TelegramNotifier:
    """Telegram when a bot token and chat are set in .env; the console otherwise."""
    if settings.telegram_bot_token is not None and settings.telegram_chat_id:
        return TelegramNotifier(settings.telegram_bot_token.get_secret_value(), settings.telegram_chat_id)
    return ConsoleNotifier()


async def telegram_health(notifier: ConsoleNotifier | TelegramNotifier) -> dict[str, Any] | None:
    """Whether Telegram answers, checked once at start, so the console and the launcher can say so plainly."""
    if not isinstance(notifier, TelegramNotifier):
        return None
    try:
        return await asyncio.wait_for(notifier.check(), timeout=8)
    except TimeoutError:
        return {"ok": False, "error": "Telegram did not answer within 8 s"}


def telegram_tasks(
    notifier: ConsoleNotifier | TelegramNotifier, service: GatewayService, ladder: LadderRunner
) -> list[asyncio.Task[None]]:
    """The chat's buttons: resume needs the owner's TOTP code, typed in the chat; report shows the key's state."""
    if not isinstance(notifier, TelegramNotifier):
        return []

    async def resume(key: str, code: str) -> bool:
        if not service.verify_owner_code(code):
            return False
        ladder.resume(key)
        return True

    def report(key: str) -> str:
        snap = service.state.snapshot(key)
        return f"{key}: {ladder.ladder.mode(key)}, day P&L Rs {snap.day_pnl_inr:,}, net delta {snap.net_delta_btc} BTC"

    return [asyncio.create_task(notifier.poll(resume=resume, report=report))]


async def load_forecaster(watcher: Watcher, kind: str) -> None:
    """Toto takes seconds to load: it loads off the event loop while the watch runs on the EWMA."""
    watcher.set_forecaster(await asyncio.to_thread(build_forecaster, kind))


def seed_live_stress(service: GatewayService, watcher: Watcher, *, hours: int = 26) -> list[asyncio.Task[None]]:
    """Prime the stress baseline with the last day of mark candles (unsigned public reads): testnet's on testnet,
    Delta India's on paper."""
    venue = service.venue
    if isinstance(venue, DeltaTestnetVenue):
        rest, where = venue.rest, "testnet"
    elif isinstance(venue, PaperVenue):
        rest, where = venue.live.rest, "Delta India"
    else:
        return []
    symbol = watcher.config.stress_symbol

    async def run() -> None:
        end = int(time.time())
        try:
            candles = await rest.get_candles(f"MARK:{symbol}", "1m", end - hours * 3600, end)
        except Exception as exc:  # the watch still runs; the z-score just waits for live history
            log.warning("stress baseline not seeded from %s: %s", where, exc)
            return
        closes: Iterable[tuple[float, float]] = [(float(c["time"]), float(c["close"])) for c in candles]
        await asyncio.to_thread(watcher.seed_stress, closes)
        log.info("stress baseline seeded with %d %s minutes of %s", len(candles), where, symbol)

    return [asyncio.create_task(run())]


async def _stop_desk(app: FastAPI) -> None:
    desk = getattr(app.state, "desk", None)
    if desk is not None and desk.running:
        await desk.stop()


async def _stop_tasks(tasks: list[asyncio.Task[Any]]) -> None:
    for task in tasks:
        task.cancel()
    for task in tasks:
        with contextlib.suppress(asyncio.CancelledError):
            await task


def make_lifespan(settings: Settings | None = None, *, db: str | Path | None = None):
    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        resolved = settings or get_settings()
        # Everything opened is registered on the stack straight away, so a failed start-up still closes it (in reverse).
        async with contextlib.AsyncExitStack() as stack:
            lane_store = LaneStore(db if db is not None else db_path(resolved))
            stack.callback(lane_store.close)
            # One clock for the whole stack: the wall clock, or on the replay one REPLAY_SPEED times faster.
            replay = resolved.kavach_venue == "replay"
            speed = float(resolved.replay_speed) if replay else 1.0
            clock: Callable[[], float] = ReplayClock(speed=speed) if replay else time.time
            venue = choose_venue(resolved, clock=clock) if replay else None
            throttles = ThrottleBook(clock=clock) if replay else ThrottleBook()
            service = await build_service(
                resolved, venue=venue, db=db, lane_store=lane_store, throttles=throttles, clock=clock
            )
            stack.push_async_callback(service.venue.aclose)
            stack.callback(service.decision_log.close)
            lanes = LaneService(lane_store, service, sources=SHADOW_WEEKS)
            lanes.ensure_learned_draft(RIYA_ID)  # a first run puts Riya's learned lane on the card, awaiting approval
            watch_log = WatchLog(db if db is not None else db_path(resolved))
            stack.callback(watch_log.close)  # flushes what the watcher buffered
            watch_config = WatchConfig(
                alpha=resolved.kavach_watch_alpha,
                method=resolved.kavach_watch_method,
                sample_seconds=5.0 if replay else 1.0,  # on the replay a tick is 5 replayed seconds
            )
            watcher = Watcher(
                service.state,
                service.bus,
                clock=clock,
                config=watch_config,
                watch_log=watch_log,
                inr_per_usd=resolved.inr_per_usd,
            )
            stack.callback(lambda: watcher.forecaster.close() if watcher.forecaster is not None else None)
            app.state.gateway = service
            app.state.lanes = lanes
            action_log = ActionLog(db if db is not None else db_path(resolved))
            stack.callback(action_log.close)
            flattener = Flattener(service, clock=clock)
            engine = ActionEngine(service, throttles=throttles, flattener=flattener, action_log=action_log, clock=clock)
            radar = HerdRadar(service.state, service.store.principal, clock=clock)
            herd = herd_hook(radar, service.bus.publish)
            ladder = LadderRunner(build_ladder(service), engine, service, clock=clock, on_trip=herd)
            app.state.herd = radar
            notifier = build_notifier(resolved)
            alerts = AlertDispatcher(service, notifier, lang=resolved.alert_lang, names=ALERT_NAMES, clock=clock)
            app.state.alerts = alerts
            app.state.scenarios = ScenarioRunner(
                service.bus,
                asyncio.get_running_loop(),
                notifier=lambda: build_notifier(resolved),
                alert_lang=resolved.alert_lang,
            )
            replay_tasks: list[asyncio.Task[None]] = []
            market = build_market(resolved, service)
            if market is not None and isinstance(service.venue, DeltaTestnetVenue):
                stack.push_async_callback(market.rest.aclose)  # a display-only feed has its own client
            await prime_market(market)
            app.state.market = market
            app.state.settings = resolved
            testnet = isinstance(service.venue, DeltaTestnetVenue)
            app.state.testnet_account = TestnetAccount(service.venue.rest, service.state) if testnet else None
            app.state.live_account = build_live_account(resolved, service)
            if app.state.live_account is not None:
                stack.push_async_callback(app.state.live_account.aclose)
            app.state.alert_channel = "telegram" if isinstance(notifier, TelegramNotifier) else "console"
            app.state.telegram = await telegram_health(notifier)
            app.state.desk = None
            stack.push_async_callback(_stop_desk, app)
            live_tasks: list[asyncio.Task[None]] = []
            if market is not None:
                live_tasks += [asyncio.create_task(market.run()), asyncio.create_task(publish_market(market, service))]
            if isinstance(service.venue, PaperVenue):
                service.venue.on_fill = owner_fills(service.state, default=RIYA_ID)
                live_tasks.append(asyncio.create_task(drive_paper(service.venue)))
            elif isinstance(service.venue, ReplayVenue):
                service.venue.on_fill = owner_fills(service.state, default=RIYA_ID)
                watcher.seed_stress(service.venue.market.closes(REPLAY_START - 24 * 3600, REPLAY_START))
                replay_tasks.append(asyncio.create_task(drive(service.venue, service.state)))
            keeper = build_heartbeat(service, watcher)
            app.state.watcher = watcher
            app.state.watch_log = watch_log
            app.state.ladder = ladder
            app.state.engine = engine
            app.state.action_log = action_log
            app.state.heartbeat = keeper
            token = resolved.kavach_admin_token
            app.state.admin_token = token.get_secret_value() if token else None
            agent_token = resolved.client_tokens().get(AGENT_ID)
            app.state.agent_token = agent_token.get_secret_value() if agent_token else None
            tasks = [
                asyncio.create_task(service.decision_log.run()),
                asyncio.create_task(publish_state(service)),
                asyncio.create_task(watcher.run(speed=speed)),
                asyncio.create_task(load_forecaster(watcher, resolved.forecaster)),
                asyncio.create_task(ladder.run(speed=speed)),
                asyncio.create_task(observe_herd(radar, speed=speed)),
                asyncio.create_task(alerts.run()),
                *telegram_tasks(notifier, service, ladder),
                *replay_tasks,
                *live_tasks,
                *([asyncio.create_task(keeper.run())] if keeper is not None else []),
                *start_testnet_feed(resolved, service),
                *seed_live_stress(service, watcher),
            ]
            stack.push_async_callback(_stop_tasks, tasks)
            log.info(
                "KAVACH ready: venue=%s principals=%d products=%d",
                service.venue.name,
                len(service.store.snapshot().principals),
                len(service.store.snapshot().products),
            )
            yield

    return lifespan


def create_server_app(settings: Settings | None = None, *, db: str | Path | None = None) -> FastAPI:
    return create_app(
        lifespan=make_lifespan(settings, db=db),
        routers=[
            create_lane_router(),
            create_watch_router(),
            create_actions_router(),
            create_scenario_router(),
            create_alerts_router(),
            create_console_router(),
        ],
    )


app = create_server_app()
