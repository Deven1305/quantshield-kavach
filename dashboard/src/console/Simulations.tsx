// The lab: three real incidents replayed against KAVACH (offline, deterministic), beside the live product.
import { useCallback, useRef } from "react";
import { AgentPanel } from "../components/AgentPanel";
import { Guard } from "../components/Guard";
import { Icon } from "../components/icons";
import { MarketplacePanel } from "../components/MarketplacePanel";
import { ScenarioOne } from "../components/ScenarioOne";
import { Card } from "../components/ui";
import { useLive, type Which } from "../live";

const SPEEDS = [30, 60, 120, 240];

export function Simulations() {
  const { state, approvals, speed, setSpeed, focus, startScenario, stopReplay } = useLive();
  const refs = { s1: useRef<HTMLDivElement>(null), s2: useRef<HTMLDivElement>(null), s3: useRef<HTMLDivElement>(null) };
  const start = useCallback(
    async (which: Which) => {
      if (await startScenario(which)) refs[which].current?.scrollIntoView({ behavior: "smooth", block: "start" });
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [startScenario],
  );
  const running = { s1: state.s1.running, s2: Boolean(state.s2.run && !state.s2.done), s3: state.s3.running };
  return (
    <>
      <Card
        icon="play"
        title="Replay real incidents"
        subtitle="Each scenario runs inside this server against the same gate, ladder and alerts as live trading; nothing reaches an exchange."
        bodyClassName="p-4"
      >
        <div className="flex flex-wrap items-center gap-3">
          <button className="btn btn-primary" disabled={running.s1} onClick={() => void start("s1")}>
            <Icon name="trendDown" size={15} /> 1 · The 10 Oct 2025 crash
          </button>
          <button className="btn btn-primary" disabled={running.s2} onClick={() => void start("s2")}>
            <Icon name="news" size={15} /> 2 · A poisoned AI agent
          </button>
          <button className="btn btn-primary" disabled={running.s3} onClick={() => void start("s3")}>
            <Icon name="users" size={15} /> 3 · A Marketplace strategy breaks its mandate
          </button>
          <span className="faint ml-auto text-sm">Replay speed</span>
          <div className="seg" role="group" aria-label="Replay speed">
            {SPEEDS.map((s) => (
              <button key={s} aria-pressed={speed === s} onClick={() => setSpeed(s)}>
                {s}x
              </button>
            ))}
          </div>
          {running.s1 ? (
            <button className="btn btn-danger" onClick={() => void stopReplay()}>
              <Icon name="stop" size={14} /> Stop replay
            </button>
          ) : null}
        </div>
      </Card>
      <div ref={refs.s1} className="scroll-mt-24">
        <Guard name="Scenario 1">
          <ScenarioOne s1={state.s1} focus={focus === "s1"} onStart={() => void start("s1")} />
        </Guard>
      </div>
      <div className="grid grid-cols-12 gap-4">
        <div ref={refs.s2} className="col-span-12 scroll-mt-24 xl:col-span-6">
          <Guard name="Scenario 2">
            <AgentPanel s2={state.s2} approvals={approvals} decisions={state.decisions} focus={focus === "s2"} onStart={() => void start("s2")} />
          </Guard>
        </div>
        <div ref={refs.s3} className="col-span-12 scroll-mt-24 xl:col-span-6">
          <Guard name="Scenario 3">
            <MarketplacePanel s3={state.s3} focus={focus === "s3"} onStart={() => void start("s3")} />
          </Guard>
        </div>
      </div>
    </>
  );
}
