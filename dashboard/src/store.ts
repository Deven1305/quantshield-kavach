// Everything the dashboard shows, built from the server's events: every number comes from an event (rule 4).
// Live events are applied in batches; on every (re)connection the scenario panels are rebuilt from the server's
// last runs, so a reload or a dropped connection never leaves half a chart or a duplicated row.
import type { BusEvent } from "./api";

export type Row = Record<string, any>;
export type WatchPoint = { ts: number; p: number | null; alpha: number; features: Record<string, any> | null; stress: any };
export type Mode = { mode: string; since: number; cause?: string };

export type S1 = {
  run: string | null;
  speed: number | null;
  config: Row | null;
  points: Row[];
  timeline: Row[];
  herd: Row[];
  refused: number;
  result: Row | null;
  running: boolean;
  stoppedAt: number | null;
};
export type S2 = { run: string | null; startedAt: number | null; steps: Row[]; done: boolean };
export type Quote = {
  symbol: string;
  mark: number;
  ts: number;
  kind: string;
  underlying: string;
  last: number | null;
  bid: number | null;
  ask: number | null;
  spot: number | null;
  change_24h_pct: number | null;
  high_24h: number | null;
  low_24h: number | null;
  volume_usd: number | null;
  open_interest_usd: number | null;
  funding_rate_pct: number | null;
  tick: number | null;
};
export type Market = { source: string | null; age_seconds: number | null; errors?: number; quotes: Quote[] };
export type S3 = { run: string | null; result: Row | null; running: boolean };

export type State = {
  connected: boolean;
  venue: string | null;
  serverStartedAt: number | null;
  decisions: Row[];
  counts: { allow: number; deny: number; hold: number };
  reasons: Record<string, number>;
  metrics: Row | null;
  staleKeys: number | null;
  watch: Record<string, WatchPoint[]>;
  modes: Record<string, Mode>;
  market: Market | null;
  marks: Record<string, number[]>;
  keyState: Record<string, Row>;
  alerts: Row[];
  s1: S1;
  s2: S2;
  s3: S3;
};

const S1_EMPTY: S1 = {
  run: null, speed: null, config: null, points: [], timeline: [], herd: [], refused: 0, result: null, running: false,
  stoppedAt: null,
};
const S2_EMPTY: S2 = { run: null, startedAt: null, steps: [], done: false };
const S3_EMPTY: S3 = { run: null, result: null, running: false };

export const initialState: State = {
  connected: false,
  venue: null,
  serverStartedAt: null,
  decisions: [],
  counts: { allow: 0, deny: 0, hold: 0 },
  reasons: {},
  metrics: null,
  staleKeys: null,
  watch: {},
  modes: {},
  market: null,
  marks: {},
  keyState: {},
  alerts: [],
  s1: S1_EMPTY,
  s2: S2_EMPTY,
  s3: S3_EMPTY,
};

export type Action =
  | { type: "events"; events: BusEvent[] }
  | { type: "hydrate"; runs: Record<string, BusEvent[]> }
  | { type: "server"; venue: string; startedAt: number }
  | { type: "connected"; value: boolean }
  | { type: "s1-running"; value: boolean }
  | { type: "reset" };

const FEED = 200;

function addDecision(state: State, event: BusEvent, replay: boolean): State {
  if (state.decisions.some((d) => d._seq === event.seq)) return state; // already shown (a reconnect or a reload)
  const decisions = [{ ...event.data, _seq: event.seq, _replay: replay }, ...state.decisions].slice(0, FEED);
  if (replay) return { ...state, decisions };
  const outcome = event.data.decision as "allow" | "deny" | "hold";
  const reasons = { ...state.reasons };
  if (outcome === "deny") for (const r of event.data.reasons ?? []) reasons[r] = (reasons[r] ?? 0) + 1;
  return { ...state, decisions, counts: { ...state.counts, [outcome]: (state.counts[outcome] ?? 0) + 1 }, reasons };
}

function addWatch(state: State, key: string, data: Row): State {
  const series = state.watch[key] ?? [];
  const last = series.at(-1);
  if (last && data.ts <= last.ts) return state;
  const point: WatchPoint = {
    ts: data.ts, p: data.p_value ?? null, alpha: data.alpha, features: data.features ?? null, stress: data.stress,
  };
  return { ...state, watch: { ...state.watch, [key]: [...series, point].slice(-600) } };
}

const SPARK = 90; // the last three minutes of a 2-second watchlist

function addMarket(state: State, market: Market): State {
  const marks = { ...state.marks };
  for (const q of market.quotes ?? []) {
    const series = marks[q.symbol] ?? [];
    if (series.at(-1) !== q.mark || series.length < 2) marks[q.symbol] = [...series, q.mark].slice(-SPARK);
  }
  return { ...state, market, marks };
}

const dropReplay = (watch: State["watch"]) => Object.fromEntries(Object.entries(watch).filter(([k]) => !k.startsWith("replay:")));

function scenario(state: State, event: BusEvent): State {
  const data = event.data;
  if (data.scenario === "s1_crash") {
    const s1 = state.s1;
    switch (data.kind) {
      case "start":
        if (data.run && data.run === s1.run) return state;
        return { ...state, watch: dropReplay(state.watch), s1: { ...S1_EMPTY, run: data.run ?? null, speed: data.speed ?? null, running: true } };
      case "config":
        return { ...state, s1: { ...s1, config: data } };
      case "point": {
        const last = s1.points.at(-1);
        if (last && data.ts <= last.ts) return state;
        return { ...state, s1: { ...s1, points: [...s1.points, data] } };
      }
      case "timeline":
        if (s1.timeline.some((r) => r._seq === event.seq)) return state;
        return { ...state, s1: { ...s1, timeline: [...s1.timeline, { ...data, _seq: event.seq }] } };
      case "herd":
        if (s1.herd.some((h) => h._seq === event.seq)) return state;
        return { ...state, s1: { ...s1, herd: [...s1.herd, { ...data, _seq: event.seq }] } };
      case "watch":
        return addWatch(state, `replay: ${data.key}`, data);
      case "decision": {
        const next = addDecision(state, event, true);
        const refused = s1.refused + (data.decision === "deny" ? 1 : 0);
        return { ...next, s1: { ...next.s1, refused } };
      }
      case "result":
        return { ...state, s1: { ...s1, result: data, running: false } };
      case "stopped":
        return { ...state, s1: { ...s1, running: false, stoppedAt: data.at ?? null } };
      default:
        return state;
    }
  }
  if (data.scenario === "s2_agent") {
    const s2 = state.s2;
    if (data.kind === "start") {
      if (data.run && data.run === s2.run) return state;
      return { ...state, s2: { ...S2_EMPTY, run: data.run ?? null, startedAt: event.ts } };
    }
    if (data.kind === "step") {
      const last = s2.steps.at(-1);
      if (last && (data.index ?? 0) <= (last.index ?? 0)) return state;
      return { ...state, s2: { ...s2, steps: [...s2.steps, data] } };
    }
    if (data.kind === "result") return { ...state, s2: { ...s2, done: true } };
    return state;
  }
  if (data.scenario === "s3_marketplace") {
    if (data.kind === "start") {
      if (data.run && data.run === state.s3.run) return state;
      return { ...state, s3: { ...S3_EMPTY, run: data.run ?? null, running: true } };
    }
    if (data.kind === "result") return { ...state, s3: { ...state.s3, result: data, running: false } };
  }
  return state;
}

function apply(state: State, event: BusEvent): State {
  const { topic, data } = event;
  switch (topic) {
    case "decision":
      return addDecision(state, event, false);
    case "metrics":
      return { ...state, metrics: data };
    case "state": {
      const principals: Row[] = data.principals ?? [];
      const stale = principals.filter((p) => p.stale).length;
      const keyState = Object.fromEntries(principals.map((p) => [p.principal, p]));
      return { ...state, staleKeys: stale, keyState };
    }
    case "market":
      return addMarket(state, data as Market);
    case "watch":
      return addWatch(state, data.key, data);
    case "ladder":
      return { ...state, modes: { ...state.modes, [data.key]: { mode: data.to_mode, since: data.ts, cause: data.cause } } };
    case "alert":
      if (state.alerts.some((a) => a._seq === event.seq)) return state;
      return { ...state, alerts: [...state.alerts, { ...data, _seq: event.seq }].slice(-40) };
    case "scenario":
      return scenario(state, event);
    default:
      return state;
  }
}

export function reduce(state: State, action: Action): State {
  switch (action.type) {
    case "connected":
      return state.connected === action.value ? state : { ...state, connected: action.value };
    case "server":
      if (state.serverStartedAt !== null && state.serverStartedAt !== action.startedAt) {
        // the server restarted: its counters, keys and runs start again, and so does the view
        return { ...initialState, connected: state.connected, venue: action.venue, serverStartedAt: action.startedAt };
      }
      return { ...state, venue: action.venue, serverStartedAt: action.startedAt };
    case "hydrate": {
      let next = state;
      for (const [name, events] of Object.entries(action.runs)) {
        if (name === "s1_crash") next = { ...next, s1: S1_EMPTY, watch: dropReplay(next.watch) };
        if (name === "s2_agent") next = { ...next, s2: S2_EMPTY };
        if (name === "s3_marketplace") next = { ...next, s3: S3_EMPTY };
        for (const event of events) next = apply(next, event);
      }
      return next;
    }
    case "events":
      return action.events.reduce(apply, state);
    case "s1-running":
      return state.s1.running === action.value ? state : { ...state, s1: { ...state.s1, running: action.value } };
    case "reset":
      return {
        ...initialState,
        connected: state.connected,
        venue: state.venue,
        serverStartedAt: state.serverStartedAt,
        metrics: state.metrics,
        modes: state.modes,
        staleKeys: state.staleKeys,
        market: state.market,
        marks: state.marks,
        keyState: state.keyState,
        s1: { ...S1_EMPTY, running: state.s1.running },
      };
  }
}
