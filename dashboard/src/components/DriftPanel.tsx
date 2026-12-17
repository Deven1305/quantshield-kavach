import { memo, useMemo, useState } from "react";
import { Area, CartesianGrid, ComposedChart, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ist } from "../api";
import { useLive } from "../live";
import type { WatchPoint } from "../store";
import { C, axisTick, tooltipStyle } from "./colours";
import { Card, Empty, Pill } from "./ui";

const FEATURES: [string, string][] = [
  ["upnl_slope_inr_min", "P&L slope"],
  ["net_delta_btc", "Net delta"],
  ["pace_1m", "Pace"],
  ["mean_size", "Order size"],
  ["cancel_ratio", "Cancels"],
  ["error_rate", "Errors"],
];

function fmtP(p: number | null | undefined): string {
  if (p === null || p === undefined) return "calibrating";
  return p < 0.001 ? p.toExponential(1) : p.toFixed(3);
}

/** Which model draws the forecast band: Toto 2 when its worker is healthy, the EWMA while it restarts. */
function ModelPill() {
  const drift = useLive().status?.drift as { model?: string; toto_active?: boolean; note?: string; restarts?: number } | null | undefined;
  if (!drift?.model) return null;
  const note = drift.toto_active
    ? `Datadog's Toto 2 forecasts each key's behaviour${drift.restarts ? ` (restarted ${drift.restarts}x after a stall)` : ""}.`
    : `The EWMA serves the band while Toto restarts${drift.note ? `: ${drift.note}` : ""}.`;
  return (
    <Pill tone={drift.toto_active ? "good" : "warning"} icon={drift.toto_active ? "check" : "hourglass"} title={note}>
      Model: {drift.model}
    </Pill>
  );
}

export const DriftPanel = memo(function DriftPanel({ watch }: { watch: Record<string, WatchPoint[]> }) {
  const keys = Object.keys(watch).sort((a, b) => Number(b.startsWith("replay:")) - Number(a.startsWith("replay:")));
  const [chosen, setChosen] = useState<string | null>(null);
  const [feature, setFeature] = useState("upnl_slope_inr_min");
  // a running replay is what the audience is watching; otherwise Riya's live key
  const key = chosen && keys.includes(chosen) ? chosen : (keys.find((k) => k.startsWith("replay:")) ?? keys.find((k) => k.includes("riya")) ?? keys[0]);
  const series = useMemo(() => (key ? watch[key] : []), [watch, key]);
  const data = useMemo(
    () =>
      series
        .filter((p) => p.features)
        .slice(key?.startsWith("replay:") ? 0 : -300) // a replay's whole run; a live key's last five minutes
        .map((p) => {
          const f = p.features?.[feature] ?? {};
          return { t: ist(p.ts, true), value: f.value, band: [f.p10, f.p90], p: p.p === null ? null : Math.max(p.p, 1e-4), alpha: p.alpha };
        }),
    [series, feature, key],
  );
  const latest = series.at(-1);
  const flags: string[] = latest?.stress?.flags ?? [];
  const alarm = latest?.p !== null && latest?.p !== undefined && latest.p < latest.alpha;
  return (
    <Card
      icon="pulse"
      title="Drift watch"
      subtitle="Each key's behaviour against its own forecast band, and a conformal p-value against the owner's false-alarm budget (alpha)."
      right={
        <div className="flex items-center gap-2">
          <ModelPill />
          {keys.length ? (
            <select className="select" value={key} onChange={(e) => setChosen(e.target.value)} aria-label="key">
              {keys.map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
          ) : null}
        </div>
      }
    >
      {!key ? (
        <Empty icon="pulse" title="No telemetry yet">
          The watch starts with a key's first order, or with the crash replay.
        </Empty>
      ) : (
        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-3">
            <div className="seg" role="group" aria-label="feature">
              {FEATURES.map(([f, label]) => (
                <button key={f} aria-pressed={f === feature} onClick={() => setFeature(f)} title={f}>
                  {label}
                </button>
              ))}
            </div>
            <div className="ml-auto flex flex-wrap items-center gap-2">
              <span className="text-sm">
                <span className="faint">p-value </span>
                <b className="tabular-nums">{fmtP(latest?.p)}</b>
                <span className="faint"> · alpha </span>
                <b className="tabular-nums">{latest?.alpha ?? "–"}</b>
              </span>
              {alarm ? (
                <Pill tone="critical" icon="alert">
                  Drift alarm
                </Pill>
              ) : (
                <Pill tone="good" icon="check">
                  Within forecast
                </Pill>
              )}
              {flags.length ? (
                flags.map((f) => (
                  <Pill key={f} tone="serious" icon="bolt">
                    stress: {f}
                  </Pill>
                ))
              ) : (
                <Pill icon="activity">market calm</Pill>
              )}
            </div>
          </div>
          <div style={{ height: 150 }}>
            <ResponsiveContainer>
              <ComposedChart data={data} margin={{ top: 6, right: 18, bottom: 0, left: 6 }} syncId="drift">
                <CartesianGrid stroke={C.grid} vertical={false} />
                <XAxis dataKey="t" tick={axisTick} stroke={C.grid} minTickGap={60} hide />
                <YAxis tick={axisTick} stroke={C.grid} width={72} />
                <Tooltip {...tooltipStyle} />
                <Area dataKey="band" name="forecast p10 to p90" stroke="none" fill={C.series1} fillOpacity={0.18} isAnimationActive={false} />
                <Line dataKey="value" name="observed" stroke={C.series1} strokeWidth={2} dot={false} isAnimationActive={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
          <div style={{ height: 120 }}>
            <ResponsiveContainer>
              <LineChart data={data} margin={{ top: 6, right: 18, bottom: 0, left: 6 }} syncId="drift">
                <CartesianGrid stroke={C.grid} vertical={false} />
                <XAxis dataKey="t" tick={axisTick} stroke={C.grid} minTickGap={60} />
                <YAxis scale="log" domain={[1e-4, 1]} allowDataOverflow tick={axisTick} stroke={C.grid} width={72} ticks={[0.0001, 0.001, 0.01, 0.1, 1]} />
                <Tooltip {...tooltipStyle} />
                <ReferenceLine y={latest?.alpha ?? 0.001} stroke={C.critical} strokeDasharray="6 5" label={{ value: "alpha", fill: C.text2, fontSize: 11, position: "insideTopRight" }} />
                <Line dataKey="p" name="p-value" stroke={C.series2} strokeWidth={1.8} dot={false} isAnimationActive={false} connectNulls />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>
      )}
    </Card>
  );
});
