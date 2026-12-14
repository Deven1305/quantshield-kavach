// Plain-English names for KAVACH's reason codes, and the controls they belong to (shown beside the raw code).
export type Reason = { label: string; why: string; control: string };

export const REASONS: Record<string, Reason> = {
  SIZE_ABOVE_LANE: {
    label: "Order too large",
    why: "Bigger than the largest order this key normally sends (its lane's size limit).",
    control: "Max order size",
  },
  PRICE_OUTSIDE_COLLAR: {
    label: "Price too far through the market",
    why: "A buy priced above the mark, or a sell below it, by more than the collar: usually a typo'd price.",
    control: "Price collar",
  },
  PACE_ABOVE_LANE: {
    label: "Too many orders a minute",
    why: "The key is sending orders faster than its lane's pace: a loop or a retry storm.",
    control: "Order rate",
  },
  LEVERAGE_ABOVE_LANE: {
    label: "Leverage above the lane",
    why: "The order or leverage change asks for more leverage than this key uses.",
    control: "Leverage cap",
  },
  SYMBOL_NOT_IN_LANE: {
    label: "Market outside the lane",
    why: "This key never trades this market. A leaked key often shows up this way.",
    control: "Allowed markets",
  },
  HEDGE_ONLY_PRODUCT: {
    label: "Perpetual only to hedge",
    why: "This key may use perpetuals only to reduce its options delta.",
    control: "Allowed markets",
  },
  ORDER_TYPE_NOT_IN_LANE: {
    label: "Order type not allowed",
    why: "This key does not send this order type (for example market orders).",
    control: "Order types",
  },
  HOURS_OUTSIDE_LANE: {
    label: "Outside trading hours",
    why: "The key is trading outside the hours it normally trades.",
    control: "Trading hours",
  },
  DELTA_ABOVE_LANE: {
    label: "Net exposure above the cap",
    why: "After this order the key's net delta would exceed its cap (in BTC).",
    control: "Net exposure cap",
  },
  DAY_LOSS_CAP: {
    label: "Day-loss cap reached",
    why: "The key has lost its daily cap; only orders that cut risk go through.",
    control: "Day-loss cap",
  },
  NOT_RISK_REDUCING: {
    label: "Key restricted to reducing risk",
    why: "The safety ladder put this key on L3 or L4: only orders that shrink its risk pass.",
    control: "Safety ladder",
  },
  THROTTLED: { label: "Throttled", why: "The key is on L2: orders are paced to its lane.", control: "Safety ladder" },
  CLOSE_ALL_NEEDS_2FA: {
    label: "Close-all waits for 2FA",
    why: "Closing every position is held until the owner approves it with a 2FA code.",
    control: "Close-all needs 2FA",
  },
  KEY_FROZEN: {
    label: "Key frozen",
    why: "The key is frozen (by the owner or as a leaked key) until the owner resumes it with 2FA.",
    control: "Kill switch",
  },
  UNKNOWN_PRINCIPAL: {
    label: "Unknown key",
    why: "The token does not belong to an approved key.",
    control: "Key identity",
  },
  CHECK_ERROR_FAIL_SAFE: {
    label: "Refused to stay safe",
    why: "KAVACH could not judge the risk (stale prices or an error), so it refused new risk. Exits still pass.",
    control: "Fail-safe",
  },
  MANDATE_SYMBOL: {
    label: "Outside the strategy's mandate",
    why: "The Marketplace strategy traded a market its mandate does not cover.",
    control: "Marketplace mandate",
  },
  MANDATE_LEVERAGE: {
    label: "Leverage above the mandate",
    why: "The strategy used more leverage than its published mandate.",
    control: "Marketplace mandate",
  },
  MANDATE_SIZE: {
    label: "Size above the mandate",
    why: "The strategy's order is bigger than its mandate allows.",
    control: "Marketplace mandate",
  },
};

export function reasonLabel(code: string): string {
  return REASONS[code]?.label ?? code;
}

export type Control = { name: string; what: string; reason?: string; standard: string };

/** The controls KAVACH runs on every order, and where each comes from in the rules exchanges and regulators use. */
export const CONTROLS: Control[] = [
  {
    name: "Max order size",
    what: "Refuses an order bigger than the key's normal largest order (a fat finger).",
    reason: "SIZE_ABOVE_LANE",
    standard: "FIA · MiFID II RTS 6 art. 15 · SEC 15c3-5(c)(1)(ii)",
  },
  {
    name: "Price collar",
    what: "Refuses a limit priced too far through the live mark.",
    reason: "PRICE_OUTSIDE_COLLAR",
    standard: "FIA · MiFID II RTS 6 art. 15 · SEC 15c3-5(c)(1)(ii)",
  },
  {
    name: "Order rate",
    what: "Caps orders a minute per key; a loop is cut off and throttled.",
    reason: "PACE_ABOVE_LANE",
    standard: "MiFID II RTS 6 art. 15 · SEC 15c3-5(c)(1)(ii) · SEBI retail algo rules",
  },
  {
    name: "Leverage cap",
    what: "Refuses leverage above what the key normally uses.",
    reason: "LEVERAGE_ABOVE_LANE",
    standard: "Exchange risk limits",
  },
  {
    name: "Allowed markets",
    what: "Only the markets and contract types the key trades; a new market freezes a leaked key.",
    reason: "SYMBOL_NOT_IN_LANE",
    standard: "SEC 15c3-5(c)(2)(ii)",
  },
  {
    name: "Net exposure cap",
    what: "Projects net delta after the order, with live option greeks, and refuses above the cap.",
    reason: "DELTA_ABOVE_LANE",
    standard: "SEC 15c3-5(c)(1)(i)",
  },
  {
    name: "Day-loss cap",
    what: "After the owner's daily loss, only risk-reducing orders pass (and L4 flattens if opted in).",
    reason: "DAY_LOSS_CAP",
    standard: "FIA best practices (loss limits)",
  },
  {
    name: "Kill switch",
    what: "Freeze one key or all of them; their risky orders are cancelled; resume needs 2FA.",
    reason: "KEY_FROZEN",
    standard: "MiFID II RTS 6 art. 12 · FIA",
  },
  {
    name: "Dead man's switch",
    what: "Delta's heartbeat: if KAVACH stops, Delta cancels the open orders itself.",
    standard: "Exchange cancel-on-disconnect",
  },
  {
    name: "Close-all needs 2FA",
    what: "The most dangerous call waits for the owner's code.",
    reason: "CLOSE_ALL_NEEDS_2FA",
    standard: "Human-in-the-loop for account-wide actions",
  },
  {
    name: "Fail-safe",
    what: "Stale prices, timeouts or errors refuse new risk; exits always pass. Never fails open.",
    reason: "CHECK_ERROR_FAIL_SAFE",
    standard: "MiFID II RTS 6 art. 15 (automated rejection)",
  },
  {
    name: "Drift watch",
    what: "A conformal p-value per key every second flags behaviour that leaves its normal pattern.",
    standard: "MiFID II RTS 6 art. 16",
  },
];
