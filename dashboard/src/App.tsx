import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { type BusEvent, getJSON, isScenarioEvent, postJSON, subscribe } from "./api";
import { AgentPanel } from "./components/AgentPanel";
import { AlertsPanel } from "./components/AlertsPanel";
import { DecisionFeed } from "./components/DecisionFeed";
import { DriftPanel } from "./components/DriftPanel";
import { Guard } from "./components/Guard";
import { Header } from "./components/Header";
import { KpiRow } from "./components/KpiRow";
import { LadderPanel } from "./components/LadderPanel";
import { LaneCard } from "./components/LaneCard";
import { MarketplacePanel } from "./components/MarketplacePanel";
import { ScenarioOne } from "./components/ScenarioOne";
import { initialState, reduce } from "./store";

type Which = "s1" | "s2" | "s3";
const FLUSH_MS = 200; // live events are applied five times a second, so a fast replay cannot flood the page
const POLL_MS = 2000;

export default function App() {
  const [state, dispatch] = useReducer(reduce, initialState);
  const [ladder, setLadder] = useState<any>({ modes: {}, heartbeat: null });
  const [approvals, setApprovals] = useState<any[]>([]);
  const [speed, setSpeed] = useState(60);
  const [toast, setToast] = useState<string | null>(null);
  const [focus, setFocus] = useState<Which | null>(null);
  const refs = { s1: useRef<HTMLDivElement>(null), s2: useRef<HTMLDivElement>(null), s3: useRef<HTMLDivElement>(null) };

  // The live feed. On every (re)connection the view syncs with the server first: a restarted server starts the view
  // again, and the scenario panels are rebuilt from the server's last runs. Events that arrive meanwhile wait, and
  // scenario events the rebuild already holds are dropped, so nothing is drawn twice.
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

  // What the event stream does not carry: every key's mode at start, the heartbeat, pending approvals, the replay.
  useEffect(() => {
    const refresh = () => {
      getJSON<any>("/kavach/ladder")
        .then(setLadder)
        .catch(() => undefined);
      getJSON<any[]>("/kavach/approvals").then(setApprovals).catch(() => undefined);
      getJSON<any>("/kavach/scenarios/s1")
        .then((s) => dispatch({ type: "s1-running", value: Boolean(s.running) }))
        .catch(() => undefined);
    };
    refresh();
    const timer = window.setInterval(refresh, POLL_MS);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 4000);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const start = useCallback(
    async (which: Which) => {
      const r = await postJSON(`/kavach/scenarios/${which}`, which === "s1" ? { speed, pace_from: "20:40" } : {});
      if (r.status !== 202) {
        setToast(`Could not start: ${r.data?.error?.message ?? r.data?.error?.code ?? r.status}`);
        return;
      }
      refs[which].current?.scrollIntoView({ behavior: "smooth", block: "start" });
      setFocus(which);
      window.setTimeout(() => setFocus((f) => (f === which ? null : f)), 8000);
    },
    [speed],
  );
  const startS1 = useCallback(() => void start("s1"), [start]);
  const startS2 = useCallback(() => void start("s2"), [start]);
  const startS3 = useCallback(() => void start("s3"), [start]);
  const stop = useCallback(async () => {
    const r = await postJSON("/kavach/scenarios/s1/stop", {});
    setToast(r.status === 202 ? "Stopping the replay at its next minute" : "The replay was not running");
  }, []);
  const reset = useCallback(() => dispatch({ type: "reset" }), []);
  const onStart = useCallback((which: Which) => void start(which), [start]);

  const modes = useMemo(() => ({ ...(ladder.modes ?? {}), ...state.modes }), [ladder.modes, state.modes]);
  const ladderApprovals = useMemo(() => approvals.filter((a) => a.principal !== "agent-01"), [approvals]);
  const running = useMemo(
    () => ({ s1: state.s1.running, s2: Boolean(state.s2.run && !state.s2.done), s3: state.s3.running }),
    [state.s1.running, state.s2.run, state.s2.done, state.s3.running],
  );

  return (
    <div className="min-h-screen">
      <Header
        venue={state.venue}
        connected={state.connected}
        speed={speed}
        onSpeed={setSpeed}
        running={running}
        onStart={onStart}
        onStop={stop}
        onReset={reset}
        toast={toast}
      />
      <main className="mx-auto flex max-w-[1880px] flex-col gap-4 px-5 pt-4 pb-10">
        <Guard name="KPI row"><KpiRow metrics={state.metrics} counts={state.counts} reasons={state.reasons} heartbeat={ladder.heartbeat} staleKeys={state.staleKeys} /></Guard>
        <div className="grid grid-cols-12 gap-4">
          <div className="col-span-12 flex min-w-0 flex-col gap-4 xl:col-span-8">
            <div ref={refs.s1} className="scroll-mt-24"><Guard name="Scenario 1"><ScenarioOne s1={state.s1} focus={focus === "s1"} onStart={startS1} /></Guard></div>
            <Guard name="Drift watch"><DriftPanel watch={state.watch} /></Guard>
            <Guard name="Decision feed"><DecisionFeed decisions={state.decisions} /></Guard>
            <Guard name="Lane card"><LaneCard /></Guard>
          </div>
          <div className="col-span-12 flex min-w-0 flex-col gap-4 xl:col-span-4">
            <Guard name="Owner alerts"><AlertsPanel alerts={state.alerts} /></Guard>
            <Guard name="Safety ladder"><LadderPanel modes={modes} approvals={ladderApprovals} /></Guard>
            <div ref={refs.s2} className="scroll-mt-24"><Guard name="Scenario 2"><AgentPanel s2={state.s2} approvals={approvals} decisions={state.decisions} focus={focus === "s2"} onStart={startS2} /></Guard></div>
            <div ref={refs.s3} className="scroll-mt-24"><Guard name="Scenario 3"><MarketplacePanel s3={state.s3} focus={focus === "s3"} onStart={startS3} /></Guard></div>
          </div>
        </div>
      </main>
    </div>
  );
}
