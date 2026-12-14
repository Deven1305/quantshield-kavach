import { memo, type ReactNode } from "react";
import { inr, ms } from "../api";
import { Icon } from "./icons";

function Kpi({
  icon,
  label,
  value,
  unit,
  foot,
  accent,
}: {
  icon: string;
  label: string;
  value: ReactNode;
  unit?: string;
  foot: ReactNode;
  accent: string;
}) {
  return (
    <div className="card relative overflow-hidden px-4 pt-3.5 pb-3">
      <span className="absolute inset-x-0 top-0 h-[3px]" style={{ background: accent }} />
      <div className="flex items-center justify-between">
        <span className="eyebrow">{label}</span>
        <span className="grid h-7 w-7 place-items-center rounded-lg" style={{ color: accent, background: "var(--surface-3)" }}>
          <Icon name={icon} size={16} />
        </span>
      </div>
      <div className="mt-1.5 text-[1.85rem] leading-none font-extrabold tabular-nums">
        {value}
        {unit && value !== "–" ? <span className="muted ml-1 text-sm font-semibold">{unit}</span> : null}
      </div>
      <div className="muted mt-2 truncate text-[0.74rem]">{foot}</div>
    </div>
  );
}

function Health({ heartbeat, staleKeys, budget }: { heartbeat: any; staleKeys: number | null; budget: any }) {
  const row = (label: string, ok: boolean | null, text: ReactNode) => (
    <div className="flex items-center justify-between gap-2 text-[0.78rem] whitespace-nowrap">
      <span className="muted">{label}</span>
      <span className="inline-flex items-center gap-1.5 font-semibold">
        <span className="dot" style={{ background: ok === null ? "var(--text-tertiary)" : ok ? "var(--good)" : "var(--critical)" }} />
        {text}
      </span>
    </div>
  );
  const left = budget ? budget.remaining / budget.budget : null;
  return (
    <div className="card flex flex-col justify-center gap-1.5 px-4 py-3">
      <span className="eyebrow mb-0.5">System health</span>
      {row("Heartbeat", heartbeat ? Boolean(heartbeat.alive) : null, heartbeat ? (heartbeat.alive ? "alive" : "lapsed") : "testnet only")}
      {row("State feed", staleKeys === null ? null : staleKeys === 0, staleKeys === null ? "waiting" : staleKeys === 0 ? "fresh" : `${staleKeys} stale`)}
      <div className="text-[0.78rem] whitespace-nowrap">
        <div className="flex items-center justify-between gap-2">
          <span className="muted">Rate budget</span>
          <span className="font-semibold tabular-nums">{budget ? `${inr(budget.remaining)} left` : "testnet only"}</span>
        </div>
        <div className="bar mt-1">
          <span style={{ width: `${left === null ? 0 : Math.max(2, left * 100)}%` }} />
        </div>
      </div>
    </div>
  );
}

/** Always visible at the top: Cedar and proxy timings, the counters, refusal reasons and system health. */
export const KpiRow = memo(function KpiRow({
  metrics,
  counts,
  reasons: fallbackReasons,
  heartbeat,
  staleKeys,
}: {
  metrics: any;
  counts: { allow: number; deny: number; hold: number };
  reasons: Record<string, number>;
  heartbeat: any;
  staleKeys: number | null;
}) {
  const cedar = metrics?.cedar_us ?? {};
  const overhead = metrics?.kavach_overhead_us ?? {};
  const outcomes = metrics?.outcomes ?? { allowed: counts.allow, held: counts.hold, denied: counts.deny };
  const reasons: Record<string, number> = metrics?.reasons ?? fallbackReasons;
  const top = Object.entries(reasons)
    .filter(([r]) => r !== "CLOSE_ALL_NEEDS_2FA")
    .sort((a, b) => b[1] - a[1])
    .slice(0, 8);
  return (
    <div className="flex flex-col gap-3">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
        <Kpi icon="gauge" label="Cedar check p99" value={ms(cedar.p99)} unit="ms" foot={`p50 ${ms(cedar.p50)} ms · the inline policy`} accent="var(--brand)" />
        <Kpi icon="timer" label="Overhead p99" value={ms(overhead.p99)} unit="ms" foot={`p50 ${ms(overhead.p50)} ms · all of KAVACH`} accent="var(--brand)" />
        <Kpi icon="checkCircle" label="Allowed" value={inr(outcomes.allowed ?? 0)} foot="reached the venue" accent="var(--good)" />
        <Kpi icon="hourglass" label="Throttled" value={inr(reasons.THROTTLED ?? 0)} foot="paced to the lane" accent="var(--warning)" />
        <Kpi icon="ban" label="Denied" value={inr(outcomes.denied ?? 0)} foot="KAVACH_BLOCKED" accent="var(--critical)" />
        <Kpi icon="lock" label="Held for 2FA" value={inr(outcomes.held ?? 0)} foot="waiting for the owner" accent="var(--warning)" />
        <Health heartbeat={heartbeat} staleKeys={staleKeys} budget={metrics?.rate_limit} />
      </div>
      {top.length ? (
        <div className="card flex items-center gap-3 overflow-x-auto px-4 py-2.5">
          <span className="eyebrow flex-none">Why orders were refused</span>
          {top.map(([reason, count]) => (
            <span key={reason} className="inline-flex flex-none items-center gap-1.5">
              <span className="code-chip">{reason}</span>
              <b className="tabular-nums text-sm">{count}</b>
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
});
