"""Starting lanes for quiet keys (under 30 orders in the shadow week), by bot archetype.

A template is deliberately narrow: the owner widens it on the lane card if the bot needs more. The day-loss cap is
always the owner's own number, so every template carries 0 here and the fitter fills in the owner's cap.
"""

from __future__ import annotations

from kavach.delta.models import CALL, PERPETUAL, PUT
from kavach.gateway.entities import Lane

TEMPLATES: dict[str, Lane] = {
    "options_seller": Lane(
        allowed_underlyings=("BTC",),
        allowed_kinds=(CALL, PUT, PERPETUAL),
        perp_hedge_only=True,
        allowed_order_types=("limit_order", "market_order"),
        max_size=100,
        max_leverage_x100=500,
        max_pace_1m=10,
        max_net_delta_milli=200,
        day_loss_cap_inr=0,
    ),
    "perp_grid": Lane(
        allowed_underlyings=("BTC", "ETH"),
        allowed_kinds=(PERPETUAL,),
        allowed_order_types=("limit_order",),
        max_size=200,
        max_leverage_x100=1000,
        max_pace_1m=30,
        max_net_delta_milli=500,
        day_loss_cap_inr=0,
    ),
    "trend_follower": Lane(
        allowed_underlyings=("BTC", "ETH"),
        allowed_kinds=(PERPETUAL,),
        allowed_order_types=("limit_order", "market_order"),
        max_size=300,
        max_leverage_x100=500,
        max_pace_1m=6,
        max_net_delta_milli=1000,
        day_loss_cap_inr=0,
    ),
    "market_maker_lite": Lane(
        allowed_underlyings=("BTC",),
        allowed_kinds=(PERPETUAL,),
        allowed_order_types=("limit_order",),
        max_size=50,
        max_leverage_x100=300,
        max_pace_1m=60,
        max_net_delta_milli=200,
        day_loss_cap_inr=0,
    ),
    "agent_default": Lane(
        allowed_underlyings=("BTC",),
        allowed_kinds=(PERPETUAL,),
        allowed_order_types=("limit_order",),
        max_size=10,
        max_leverage_x100=500,
        max_pace_1m=10,
        max_net_delta_milli=50,
        day_loss_cap_inr=0,
    ),
}
