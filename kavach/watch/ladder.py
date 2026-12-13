"""The ladder: per key, watch events, gate denials and risk state become a lane mode (build guide 6.4).

| Mode | Trigger (defaults in ``LadderConfig``) | Exit |
|---|---|---|
| L1_NUDGE | a watch alarm: p < alpha | a cool-down with no trigger |
| L2_THROTTLE | a PACE_ABOVE_LANE denial, or p < alpha/10 on 3 of the last 10 ticks | a quiet cool-down |
| L3_RISK_REDUCING | a hard-limit denial (size, leverage, symbol, hedge-only, delta, day loss), or market stress
  while the absolute net delta is at 80% of the lane's cap or more | the owner's TOTP |
| L4_FLATTEN | day loss at or over the cap for 5 s, only if the lane opted in (otherwise L3) | the owner's TOTP |
| FROZEN_2FA | a leaked-key pattern (an order in an underlying the lane never had, with no position in it), or the
  owner's request | the owner's TOTP |

The ladder only decides; the actions engine applies a mode to the gate and runs its side effects. Escalation is
immediate. L1 and L2 step down to NORMAL after a cool-down without any trigger (hysteresis: a key that keeps tripping
stays up). L3, L4 and FROZEN_2FA never step down on their own. Every transition carries the numbers that caused it.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from kavach.gateway import reasons as R
from kavach.gateway.entities import PrincipalRecord

NORMAL, L1, L2, L3, L4, FROZEN = (
    "NORMAL",
    "L1_NUDGE",
    "L2_THROTTLE",
    "L3_RISK_REDUCING",
    "L4_FLATTEN",
    "FROZEN_2FA",
)
RANK = {NORMAL: 0, L1: 1, L2: 2, L3: 3, FROZEN: 3, L4: 4}
STICKY = frozenset({L3, L4, FROZEN})  # leave only through the owner's TOTP
HARD_LIMITS = frozenset(
    {
        R.SIZE_ABOVE_LANE,
        R.LEVERAGE_ABOVE_LANE,
        R.SYMBOL_NOT_IN_LANE,
        R.HEDGE_ONLY_PRODUCT,
        R.DELTA_ABOVE_LANE,
        R.DAY_LOSS_CAP,
    }
)


@dataclass(frozen=True)
class LadderConfig:
    cooldown_seconds: float = 300.0
    strong_divisor: float = 10.0  # a strong alarm is p < alpha / 10
    strong_needed: int = 3
    strong_window: int = 10
    delta_near_cap: float = 0.8
    breach_seconds: float = 5.0


@dataclass(frozen=True)
class Transition:
    key: str
    ts: float
    from_mode: str
    to_mode: str
    cause: str
    numbers: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "ts": self.ts,
            "from_mode": self.from_mode,
            "to_mode": self.to_mode,
            "cause": self.cause,
            "numbers": dict(self.numbers),
        }


@dataclass
class _KeyState:
    mode: str = NORMAL
    since: float = 0.0
    last_trigger: float = 0.0
    strong: deque[bool] = field(default_factory=deque)
    loss_breach_since: float | None = None


class Ladder:
    def __init__(
        self,
        principal: Callable[[str], PrincipalRecord | None],
        *,
        underlying_of: Callable[[str], str | None] = lambda _symbol: None,
        has_position_in: Callable[[str, str], bool] = lambda _key, _underlying: False,
        config: LadderConfig | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._principal = principal
        self._underlying_of = underlying_of
        self._has_position_in = has_position_in
        self.config = config or LadderConfig()
        self._clock = clock
        self._keys: dict[str, _KeyState] = {}

    # ------------------------------------------------------------------ state

    def _state(self, key: str) -> _KeyState:
        if key not in self._keys:
            self._keys[key] = _KeyState(strong=deque(maxlen=self.config.strong_window))
        return self._keys[key]

    def mode(self, key: str) -> str:
        return self._keys[key].mode if key in self._keys else NORMAL

    def modes(self) -> dict[str, dict[str, Any]]:
        return {k: {"mode": s.mode, "since": s.since} for k, s in sorted(self._keys.items())}

    def _move(self, key: str, target: str, now: float, cause: str, numbers: Mapping[str, Any]) -> Transition:
        state = self._state(key)
        transition = Transition(key, now, state.mode, target, cause, dict(numbers))
        state.mode, state.since, state.last_trigger = target, now, now
        if target == NORMAL:
            state.strong.clear()
            state.loss_breach_since = None
        return transition

    def _escalate(self, key: str, target: str, now: float, cause: str, numbers: Mapping[str, Any]) -> Transition | None:
        state = self._state(key)
        current = state.mode
        if RANK[target] >= RANK[current]:
            state.last_trigger = now  # any trigger at or above the current level restarts the cool-down
        if target == current or RANK[target] < RANK[current]:
            return None
        if current == FROZEN and target == L3:
            return None  # frozen already allows only risk-reducing orders
        return self._move(key, target, now, cause, numbers)

    # ------------------------------------------------------------------ triggers

    def on_watch(self, event: Mapping[str, Any]) -> Transition | None:
        key, now = str(event["key"]), float(event["ts"])
        p, alpha = event.get("p_value"), float(event.get("threshold") or event.get("alpha") or 0.0)
        state = self._state(key)
        state.strong.append(p is not None and p < alpha / self.config.strong_divisor)
        features = event.get("features") or {}
        top = event.get("top_feature")
        drift = {"p_value": p, "alpha": alpha, "top_feature": top, **(features.get(top) or {})}
        candidates: list[tuple[str, str, dict[str, Any]]] = []
        if event.get("alarm"):
            candidates.append((L1, "drift: p-value under the owner's alpha", drift))
        if sum(state.strong) >= self.config.strong_needed:
            strong = {**drift, "strong_ticks": sum(state.strong), "window": len(state.strong)}
            candidates.append((L2, f"persistent drift: p < alpha/{self.config.strong_divisor:g} repeatedly", strong))
        stress = event.get("stress") or {}
        principal = self._principal(key)
        delta = (features.get("net_delta_btc") or {}).get("value")
        if stress.get("stressed") and principal is not None and delta is not None:
            cap = principal.lane.max_net_delta_milli
            delta_milli = abs(float(delta)) * 1000
            if cap > 0 and delta_milli >= self.config.delta_near_cap * cap:
                numbers = {"net_delta_milli": round(delta_milli), "cap_milli": cap, "stress": stress.get("flags")}
                candidates.append((L3, "market stress with net delta near the lane cap", numbers))
        if not candidates:
            return None
        target, cause, numbers = max(candidates, key=lambda c: RANK[c[0]])
        return self._escalate(key, target, now, cause, numbers)

    def on_decision(self, event: Mapping[str, Any]) -> Transition | None:
        if event.get("decision") != "deny":
            return None
        key, now = str(event["principal"]), float(event.get("ts") or self._clock())
        reasons = set(event.get("reasons") or [])
        numbers = {"reasons": sorted(reasons), "symbol": event.get("symbol"), "size": event.get("size")}
        principal = self._principal(key)
        if R.SYMBOL_NOT_IN_LANE in reasons and principal is not None:
            underlying = self._underlying_of(str(event.get("symbol") or ""))
            unseen = underlying is not None and underlying not in principal.lane.allowed_underlyings
            if unseen and not self._has_position_in(key, underlying):
                cause = f"leaked-key pattern: an order in {underlying}, which this key never traded"
                return self._escalate(key, FROZEN, now, cause, {**numbers, "underlying": underlying})
        if reasons & HARD_LIMITS:
            return self._escalate(
                key, L3, now, "hard-limit denial: " + ", ".join(sorted(reasons & HARD_LIMITS)), numbers
            )
        if R.PACE_ABOVE_LANE in reasons:
            return self._escalate(key, L2, now, "pace above the lane", numbers)
        return None

    def on_risk(self, key: str, now: float, day_pnl_inr: int) -> Transition | None:
        """Day loss against the owner's cap: L4 (or L3 without the opt-in) once the breach has lasted long enough."""
        principal = self._principal(key)
        state = self._state(key)
        if principal is None or principal.lane.day_loss_cap_inr <= 0:
            return None
        cap = principal.lane.day_loss_cap_inr
        if -day_pnl_inr < cap:
            state.loss_breach_since = None
            return None
        if state.loss_breach_since is None:
            state.loss_breach_since = now
        lasted = now - state.loss_breach_since
        if lasted < self.config.breach_seconds:
            return None
        target = L4 if principal.l4_enabled else L3
        numbers = {"day_pnl_inr": day_pnl_inr, "cap_inr": cap, "breach_seconds": round(lasted, 1)}
        return self._escalate(key, target, now, "day loss at the owner's cap", numbers)

    def on_tick(self, now: float) -> list[Transition]:
        """Cool-downs: L1 and L2 step down after a quiet spell."""
        out = []
        for key, state in self._keys.items():
            quiet = now - state.last_trigger
            if state.mode in (L1, L2) and quiet >= self.config.cooldown_seconds:
                out.append(self._move(key, NORMAL, now, "cool-down: no trigger", {"quiet_seconds": round(quiet)}))
        return out

    # ------------------------------------------------------------------ the owner

    def resume(self, key: str, now: float | None = None) -> Transition | None:
        """The owner's TOTP-confirmed resume (the caller checks the code): back to NORMAL from any mode."""
        now = self._clock() if now is None else now
        if self.mode(key) == NORMAL:
            return None
        return self._move(key, NORMAL, now, "owner resume (TOTP)", {})

    def force(
        self, key: str, mode: str, now: float | None = None, *, cause: str = "owner request"
    ) -> Transition | None:
        """Set a mode directly (the owner's freeze, or a demo forcing L3/L4); the caller enforces who may lower it."""
        if mode not in RANK:
            raise ValueError(f"unknown mode {mode}")
        now = self._clock() if now is None else now
        if self.mode(key) == mode:
            return None
        return self._move(key, mode, now, cause, {})
