import { memo, useEffect, useState } from "react";
import { ist } from "../api";
import { Icon } from "./icons";
import { Pill } from "./ui";

const VENUES: Record<string, { label: string; tone: "good" | "brand" | "warning" }> = {
  testnet: { label: "Delta testnet", tone: "good" },
  "dry-run": { label: "Dry run", tone: "brand" },
  replay: { label: "Replay venue", tone: "warning" },
};

function Clock() {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(timer);
  }, []);
  return (
    <span className="inline-flex items-center gap-2 text-sm font-semibold tabular-nums">
      <Icon name="clock" size={16} className="faint" />
      {ist(now, true)} <span className="faint text-xs font-bold">IST</span>
    </span>
  );
}

const SPEEDS: [number, string][] = [
  [30, "30×"],
  [60, "60×"],
  [120, "120×"],
  [0, "Max"],
];

type Which = "s1" | "s2" | "s3";

export const Header = memo(function Header({
  venue,
  connected,
  speed,
  onSpeed,
  running,
  onStart,
  onStop,
  onReset,
  toast,
}: {
  venue: string | null;
  connected: boolean;
  speed: number;
  onSpeed: (speed: number) => void;
  running: Record<Which, boolean>;
  onStart: (which: Which) => void;
  onStop: () => void;
  onReset: () => void;
  toast: string | null;
}) {
  const v = venue ? (VENUES[venue] ?? { label: venue, tone: "brand" as const }) : null;
  const scenario = (which: Which, n: number, title: string) =>
    which === "s1" && running.s1 ? (
      <button className="btn btn-danger" onClick={onStop} title="Stop the crash replay where it is">
        <Icon name="stop" size={15} /> Stop 1
      </button>
    ) : (
      <button className="btn btn-primary" disabled={running[which]} onClick={() => onStart(which)}>
        <Icon name="play" size={15} />
        <span className="opacity-80">{n}</span> {title}
      </button>
    );
  return (
    <header className="sticky top-0 z-30 border-b border-[var(--line)] bg-[rgba(9,14,27,0.86)] backdrop-blur-md">
      <div className="mx-auto flex max-w-[1880px] flex-wrap items-center gap-x-5 gap-y-2 px-5 py-2.5">
        <div className="flex items-center gap-3">
          <span className="grid h-10 w-10 place-items-center rounded-xl bg-gradient-to-br from-[#4ea1ff] to-[#1f5fb8] text-white shadow-[0_6px_20px_rgba(78,161,255,0.35)]">
            <Icon name="shieldCheck" size={24} />
          </span>
          <div className="leading-tight">
            <div className="text-[1.35rem] font-extrabold tracking-[0.14em]">KAVACH</div>
            <div className="faint hidden text-[0.72rem] font-semibold xl:block">pre-trade safety layer · Delta Exchange India</div>
          </div>
        </div>
        {v ? (
          <Pill tone={v.tone} icon="database">
            {v.label}
          </Pill>
        ) : null}
        <Clock />
        {connected ? (
          <span className="inline-flex items-center gap-2 text-sm font-semibold">
            <span className="dot live bg-[var(--good)]" /> Live
          </span>
        ) : (
          <Pill tone="warning" icon="wifiOff">
            Reconnecting
          </Pill>
        )}
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <span className="eyebrow mr-1">Replay speed</span>
          <div className="seg" role="group" aria-label="replay speed">
            {SPEEDS.map(([value, label]) => (
              <button key={value} aria-pressed={speed === value} onClick={() => onSpeed(value)}>
                {label}
              </button>
            ))}
          </div>
          {scenario("s1", 1, "Crash replay")}
          {scenario("s2", 2, "AI agent")}
          {scenario("s3", 3, "Marketplace")}
          <button className="btn" onClick={onReset} title="Clear the panels; the server keeps its state">
            <Icon name="reset" size={15} /> Reset view
          </button>
        </div>
      </div>
      {toast ? (
        <div className="appear mx-auto max-w-[1880px] px-5 pb-2">
          <span className="pill" data-tone="brand">
            {toast}
          </span>
        </div>
      ) : null}
    </header>
  );
});
