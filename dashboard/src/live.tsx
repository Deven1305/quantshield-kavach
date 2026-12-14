// The console's live data, shared by every page: the server's event stream (decisions, state, market, alerts, the
// ladder, scenarios) and what it does not carry (keys, account, ladder snapshot, approvals, desk), polled.
// Every number a page shows comes from here, so from the server's event log or state cache (rule 4).
import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { type BusEvent, getJSON, isScenarioEvent, postJSON, subscribe } from "./api";
import { type Action, initialState, reduce, type State } from "./store";

const FLUSH_MS = 200; // live events are applied five times a second, so a fast replay cannot flood the page
const POLL_MS = 2000;
const SLOW_POLL_MS = 6000;

export type Which = "s1" | "s2" | "s3";

export type Live = {
  state: State;
  dispatch: (action: Action) => void;
  ladder: { modes: Record<string, { mode: string; since: number } | string>; heartbeat: any; throttles?: any };
  approvals: any[];
  keys: any[];
  status: any;
  account: any;
  liveAccount: any;
  desk: any;
  equity: { ts: number; value: number }[];
  refresh: () => void;
  toast: string | null;
  notify: (message: string) => void;
  speed: number;
  setSpeed: (speed: number) => void;
  focus: Which | null;
  startScenario: (which: Which) => Promise<boolean>;
  stopReplay: () => Promise<void>;
  ticket: TicketSeed | null;
  openTicket: (seed?: TicketSeed) => void;
  closeTicket: () => void;
};

export type TicketSeed = {
  principal?: string;
  symbol?: string;
  side?: "buy" | "sell";
  size?: number;
  orderType?: "limit_order" | "market_order";
  price?: string;
  reduceOnly?: boolean;
};

const LiveContext = createContext<Live | null>(null);

export function useLive(): Live {
  const live = useContext(LiveContext);
  if (!live) throw new Error("useLive outside LiveProvider");
  return live;
}

export function LiveProvider({ children }: { children: ReactNode }) {
  const [state, dispatch] = useReducer(reduce, initialState);
  const [ladder, setLadder] = useState<Live["ladder"]>({ modes: {}, heartbeat: null });
  const [approvals, setApprovals] = useState<any[]>([]);
  const [keys, setKeys] = useState<any[]>([]);
  const [status, setStatus] = useState<any>(null);
  const [account, setAccount] = useState<any>(null);
  const [liveAccount, setLiveAccount] = useState<any>(null);
  const [desk, setDesk] = useState<any>(null);
  const [equity, setEquity] = useState<{ ts: number; value: number }[]>([]);
  const [toast, setToast] = useState<string | null>(null);
  const [speed, setSpeed] = useState(60);
  const [focus, setFocus] = useState<Which | null>(null);
  const [ticket, setTicket] = useState<TicketSeed | null>(null);
  const tick = useRef(0);

  // The event stream. On every (re)connection the view syncs with the server first: a restarted server starts the
  // view again, and the scenario panels are rebuilt from the server's last runs, so nothing is drawn twice.
  useEffect(() => {
    let buffer: BusEvent[] = [];
    let ready = false;
    let syncedUpTo = 0;
    let alive = true;
    const flush = () => {
      if (!ready || buffer.length === 0) return;
      const events = buffer.filter((e) => !(isScenarioEvent(e) && e.seq <= syncedUpTo));
      buffer = [];
      if (events.length) dispatch({ type: "events", events });
    };
    const sync = async () => {
      ready = false;
      try {
        const health = await getJSON<any>("/kavach/health");
        if (!alive) return;
        dispatch({ type: "server", venue: health.venue, startedAt: health.started_at });
        const runs = await getJSON<Record<string, BusEvent[]>>("/kavach/scenarios/last");
        if (!alive) return;
        syncedUpTo = Object.values(runs)
          .flat()
          .reduce((most, e) => Math.max(most, e.seq), 0);
        dispatch({ type: "hydrate", runs });
      } catch {
        syncedUpTo = 0; // the live events still come
      }
      ready = true;
      flush();
    };
    const timer = window.setInterval(flush, FLUSH_MS);
    const close = subscribe(
      (event) => buffer.push(event),
      (open) => {
        dispatch({ type: "connected", value: open });
        if (open) void sync();
      },
    );
    return () => {
      alive = false;
      window.clearInterval(timer);
      close();
    };
  }, []);

  const poll = useCallback(() => {
    tick.current += 1;
    const ok = <T,>(setter: (value: T) => void) => (value: T) => setter(value);
    getJSON<any>("/kavach/ladder").then(ok(setLadder)).catch(() => undefined);
    getJSON<any[]>("/kavach/approvals").then(ok(setApprovals)).catch(() => undefined);
    getJSON<any[]>("/kavach/keys").then(ok(setKeys)).catch(() => undefined);
    getJSON<any>("/kavach/desk").then(ok(setDesk)).catch(() => undefined);
    getJSON<any>("/kavach/account")
      .then((a) => {
        setAccount(a);
        const value = a?.equity_usd ?? a?.balance_usd;
        if (typeof value === "number") setEquity((e) => [...e, { ts: Date.now() / 1000, value }].slice(-600));
      })
      .catch(() => undefined);
    getJSON<any>("/kavach/scenarios/s1")
      .then((s) => dispatch({ type: "s1-running", value: Boolean(s.running) }))
      .catch(() => undefined);
    if (tick.current % Math.round(SLOW_POLL_MS / POLL_MS) === 1) {
      getJSON<any>("/kavach/console/status").then(ok(setStatus)).catch(() => undefined);
      // the trader's real Delta India account (read-only); the server reads it at most every 10 s
      getJSON<any>("/kavach/account/live").then(ok(setLiveAccount)).catch(() => undefined);
    }
  }, []);

  useEffect(() => {
    poll();
    const timer = window.setInterval(poll, POLL_MS);
    return () => window.clearInterval(timer);
  }, [poll]);

  // a restarted server starts the equity curve again
  useEffect(() => setEquity([]), [state.serverStartedAt]);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 4500);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const startScenario = useCallback(
    async (which: Which) => {
      const r = await postJSON(`/kavach/scenarios/${which}`, which === "s1" ? { speed, pace_from: "20:40" } : {});
      if (r.status !== 202) {
        setToast(`Could not start: ${r.data?.error?.message ?? r.data?.error?.code ?? r.status}`);
        return false;
      }
      setFocus(which);
      window.setTimeout(() => setFocus((f) => (f === which ? null : f)), 8000);
      return true;
    },
    [speed],
  );

  const stopReplay = useCallback(async () => {
    const r = await postJSON("/kavach/scenarios/s1/stop", {});
    setToast(r.status === 202 ? "Stopping the replay at its next minute" : "The replay was not running");
  }, []);

  const value = useMemo<Live>(
    () => ({
      state,
      dispatch,
      ladder,
      approvals,
      keys,
      status,
      account,
      liveAccount,
      desk,
      equity,
      refresh: poll,
      toast,
      notify: setToast,
      speed,
      setSpeed,
      focus,
      startScenario,
      stopReplay,
      ticket,
      openTicket: (seed?: TicketSeed) => setTicket(seed ?? {}),
      closeTicket: () => setTicket(null),
    }),
    [state, ladder, approvals, keys, status, account, liveAccount, desk, equity, poll, toast, speed, focus, startScenario, stopReplay, ticket],
  );
  return <LiveContext.Provider value={value}>{children}</LiveContext.Provider>;
}

/** The ladder mode of every key: the polled snapshot, overridden by the live transitions the stream brought. */
export function useModes(): Record<string, string> {
  const { ladder, state } = useLive();
  return useMemo(() => {
    // the ladder snapshot sends {mode, since} per key; live transitions override it
    const modes: Record<string, string> = {};
    for (const [key, m] of Object.entries(ladder.modes ?? {})) modes[key] = typeof m === "string" ? m : (m as any)?.mode ?? "NORMAL";
    for (const [key, m] of Object.entries(state.modes)) modes[key] = m.mode;
    return modes;
  }, [ladder.modes, state.modes]);
}

export const VENUES: Record<string, { label: string; detail: string; tone: "brand" | "good" | "neutral" | "warning" }> = {
  paper: { label: "Paper trading", detail: "Live Delta India prices, simulated account", tone: "brand" },
  "delta-testnet": { label: "Delta India testnet", detail: "Real exchange, test funds", tone: "good" },
  "dry-run": { label: "Dry run", detail: "Offline, fixed prices, nothing fills", tone: "neutral" },
  replay: { label: "Crash replay", detail: "10 Oct 2025, replayed", tone: "warning" },
};
