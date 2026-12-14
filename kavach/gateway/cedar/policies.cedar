// KAVACH policies. Policies are generic; each principal's lane is data on its entity.
// One permit for approved principals, one forbid per rule. The @id of each forbid is the reason code returned to
// the client. Risk-reducing orders (they shrink a position or the absolute net delta) pass every lane limit.
// CancelOrder and CancelAll have no forbid: cancels always reduce risk.

@id("BASE_PERMIT")
permit (principal, action, resource)
when { principal.approved };

@id("UNKNOWN_PRINCIPAL")
forbid (principal, action, resource)
unless { principal.approved };

// ---- lane limits for API keys ----

@id("SYMBOL_NOT_IN_LANE")
forbid (principal is Kavach::ApiKey, action in [Kavach::Action::"PlaceOrder", Kavach::Action::"EditOrder"], resource)
unless {
  (principal.lane.allowed_underlyings.contains(resource.underlying) &&
   principal.lane.allowed_kinds.contains(resource.kind)) ||
  context.risk_reducing
};

@id("HEDGE_ONLY_PRODUCT")
forbid (principal is Kavach::ApiKey, action == Kavach::Action::"PlaceOrder", resource)
when { principal.lane.perp_hedge_only && resource.kind == "perpetual_futures" && !context.risk_reducing };

@id("ORDER_TYPE_NOT_IN_LANE")
forbid (principal is Kavach::ApiKey, action in [Kavach::Action::"PlaceOrder", Kavach::Action::"EditOrder"], resource)
unless { principal.lane.allowed_order_types.contains(context.order_type) || context.risk_reducing };

@id("SIZE_ABOVE_LANE")
forbid (principal is Kavach::ApiKey, action in [Kavach::Action::"PlaceOrder", Kavach::Action::"EditOrder"], resource)
when { context.size > principal.lane.max_size && !context.risk_reducing };

@id("LEVERAGE_ABOVE_LANE")
forbid (principal is Kavach::ApiKey, action in [Kavach::Action::"PlaceOrder", Kavach::Action::"SetLeverage"], resource)
when { context.leverage_x100 > principal.lane.max_leverage_x100 && !context.risk_reducing };

@id("PACE_ABOVE_LANE")
forbid (principal is Kavach::ApiKey, action in [Kavach::Action::"PlaceOrder", Kavach::Action::"EditOrder"], resource)
when { context.pace_1m > principal.lane.max_pace_1m && !context.risk_reducing };

@id("HOURS_OUTSIDE_LANE")
forbid (principal is Kavach::ApiKey, action in [Kavach::Action::"PlaceOrder", Kavach::Action::"EditOrder"], resource)
when { !context.in_lane_hours && !context.risk_reducing };

// ---- portfolio limits, for keys and strategies alike ----

@id("DELTA_ABOVE_LANE")
forbid (principal, action in [Kavach::Action::"PlaceOrder", Kavach::Action::"EditOrder"], resource)
when { context.abs_net_delta_after_milli > principal.lane.max_net_delta_milli && !context.risk_reducing };

@id("DAY_LOSS_CAP")
forbid (principal, action in [Kavach::Action::"PlaceOrder", Kavach::Action::"EditOrder"], resource)
when { context.day_loss_inr >= principal.lane.day_loss_cap_inr && !context.risk_reducing };

// ---- price collar, for keys and strategies alike ----
// A limit price further through the mark than the collar (a fat-fingered price) is refused. Python computes how far
// through, in basis points; it is 0 for a passive price, a market order or an unknown mark, and the collar is 0
// (off) for options, whose prices legitimately sit far from their marks.

@id("PRICE_OUTSIDE_COLLAR")
forbid (principal, action in [Kavach::Action::"PlaceOrder", Kavach::Action::"EditOrder"], resource)
when { context.collar_bps > 0 && context.price_dev_bps > context.collar_bps && !context.risk_reducing };

// ---- ladder modes ----

@id("THROTTLED")
forbid (principal, action in [Kavach::Action::"PlaceOrder", Kavach::Action::"EditOrder"], resource)
when { context.throttle_exceeded && !context.risk_reducing };

@id("NOT_RISK_REDUCING")
forbid (principal, action in [Kavach::Action::"PlaceOrder", Kavach::Action::"EditOrder"], resource)
when { ["L3_RISK_REDUCING", "L4_FLATTEN"].contains(principal.lane_mode) && !context.risk_reducing };

@id("KEY_FROZEN")
forbid (principal, action in [Kavach::Action::"PlaceOrder", Kavach::Action::"EditOrder", Kavach::Action::"SetLeverage"], resource)
when { principal.lane_mode == "FROZEN_2FA" && !context.risk_reducing };

// ---- the most dangerous call ----

@id("CLOSE_ALL_NEEDS_2FA")
forbid (principal, action == Kavach::Action::"CloseAllPositions", resource)
unless { context.owner_2fa_ok };

// ---- Marketplace mandates (principal = Strategy) ----

@id("MANDATE_SYMBOL")
forbid (principal is Kavach::Strategy, action in [Kavach::Action::"PlaceOrder", Kavach::Action::"EditOrder"], resource)
unless {
  (principal.lane.allowed_underlyings.contains(resource.underlying) &&
   principal.lane.allowed_kinds.contains(resource.kind)) ||
  context.risk_reducing
};

@id("MANDATE_LEVERAGE")
forbid (principal is Kavach::Strategy, action in [Kavach::Action::"PlaceOrder", Kavach::Action::"SetLeverage"], resource)
when { context.leverage_x100 > principal.lane.max_leverage_x100 && !context.risk_reducing };

@id("MANDATE_SIZE")
forbid (principal is Kavach::Strategy, action in [Kavach::Action::"PlaceOrder", Kavach::Action::"EditOrder"], resource)
when { context.size > principal.lane.max_size && !context.risk_reducing };
