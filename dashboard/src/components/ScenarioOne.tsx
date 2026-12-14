import { memo, useMemo } from "react";
import { CartesianGrid, Line, LineChart, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { inr, ist } from "../api";
import type { S1 } from "../store";
import { C, axisTick, tooltipStyle } from "./colours";
import { Icon } from "./icons";
import { Card, Empty, MODES, ModePill, Pill, Stat, type Tone } from "./ui";

const RIYA = "riya-7f2a";

type Point = { t: string; ts: number; a: number; b: number; liquidated: boolean; mode: string; aDelta: number; bDelta: number };
type Mark = { ts: number; tone: Tone; icon: string; title: string; detail: string; chart?: string };

/** What happened to Riya's key, in order: the ladder, the flatten, the herd warning, the storm, Bot A's liquidation. */
function marks(s1: S1, points: Point[]): Mark[] {
  const out: Mark[] = [];
  let l1 = false;
  for (const row of s1.timeline) {
    if (row.key !== RIYA) continue; // the fleet's moves are in the herd line
    if (row.topic === "ladder") {
      const to = String(row.to_mode);
      const m = MODES[to];
      const tone: Tone = to === "NORMAL" ? "good" : (m?.tone ?? "warning");
      const chart = to === "L1_NUDGE" && !l1 ? "L1 drift alarm" : to === "L4_FLATTEN" ? "L4 flatten" : undefined;
      if (to === "L1_NUDGE") l1 = true;
      out.push({ ts: row.ts, tone, icon: m?.icon ?? "ladder", title: to === "NORMAL" ? "Back to normal" : (m?.label ?? to), detail: String(row.cause ?? ""), chart });
    } else if (row.topic === "action" && row.action === "flatten") {
      const left = Object.keys(row.result?.residual ?? {}).length;
      const detail = `${row.result?.orders ?? "?"} reduce-only orders, ${left ? `${left} positions left` : "nothing left open"}`;
      out.push({ ts: row.ts, tone: "critical", icon: "trendDown", title: "Flatten done", detail });
    }
  }
  for (const h of s1.herd) {
    out.push({ ts: h.ts, tone: "brand", icon: "users", title: "Herd radar", detail: `${h.count} look-alike ${h.archetype} keys warned (L1 only)` });
  }
  const summary = s1.result?.summary;
  const reached = (points.at(-1)?.ts ?? 0) >= (s1.config?.storm_at ?? Infinity);
  if (s1.config?.storm_at && (summary || reached)) {
    const s = summary?.storm;
    const detail = s
      ? `Bot A resent ${s.a_sent} (${s.a_fills} filled); KAVACH refused ${s.b_denied} of Bot B's ${s.b_sent}`
      : "the venue times out on the hedge and the bot resends it with no backoff";
    out.push({ ts: s1.config.storm_at, tone: "critical", icon: "bolt", title: "Retry storm on a timeout", detail, chart: "02:45 retry storm" });
  }
  const liquidatedAt = summary?.a_liquidated_at ?? points.find((p) => p.liquidated)?.ts;
  if (liquidatedAt) out.push({ ts: liquidatedAt, tone: "critical", icon: "alert", title: "Bot A liquidated", detail: "no KAVACH: the venue closed the account" });
  return out.sort((x, y) => x.ts - y.ts);
}

const TONE_COLOUR: Record<Tone, string> = {
  good: "var(--good)",
  warning: "var(--warning)",
  serious: "var(--serious)",
  critical: "var(--critical)",
  brand: "var(--brand)",
  neutral: "var(--text-tertiary)",
};

export const ScenarioOne = memo(function ScenarioOne({ s1, focus, onStart }: { s1: S1; focus: boolean; onStart: () => void }) {
  const points: Point[] = useMemo(
    () =>
      s1.points.map((p) => ({
        t: String(p.ist).slice(0, 8),
        ts: p.ts,
        a: p.a_pnl_inr,
        b: p.b_pnl_inr,
        liquidated: p.a_liquidated,
        mode: p.b_mode,
        aDelta: p.a_delta_btc,
        bDelta: p.b_delta_btc,
      })),
    [s1.points],
  );
  const events = useMemo(() => marks(s1, points), [s1, points]);
  const labelAt = (ts: number) => points.find((p) => p.ts >= ts)?.t;
  const summary = s1.result?.summary;
  const last = points.at(-1);
  const aPnl = summary?.a_pnl_inr ?? last?.a ?? 0;
  const bPnl = summary?.b_pnl_inr ?? last?.b ?? 0;
  const liquidation = points.find((p) => p.liquidated);
  const liquidatedAt = summary?.a_liquidated_at ?? liquidation?.ts;
  const cap = s1.config?.cap_inr as number | undefined;

  const status = s1.running ? (
    <Pill tone="brand" icon="play">
      Replaying{s1.speed ? ` · ${s1.speed}×` : " · max speed"}
    </Pill>
  ) : s1.result ? (
    <Pill tone="good" icon="check">
      Finished
    </Pill>
  ) : s1.stoppedAt ? (
    <Pill tone="warning" icon="stop">
      Stopped at {ist(s1.stoppedAt)} IST
    </Pill>
  ) : null;

  return (
    <Card
      icon="activity"
      title="Scenario 1 · The 10 October 2025 crash"
      subtitle="The same short-strangle bot runs twice on the real BTC price: Bot A goes straight to the venue, Bot B goes through KAVACH."
      right={
        <>
          {last ? (
            <span className="inline-flex items-center gap-1.5 text-sm font-semibold tabular-nums">
              <Icon name="clock" size={15} className="faint" /> {last.t} <span className="faint text-xs">IST replay</span>
            </span>
          ) : null}
          {status}
        </>
      }
      focus={focus}
    >
      {points.length === 0 ? (
        s1.running ? (
          <Empty icon="activity" title="Loading the replay…">
            The first minutes before the market opens run at full speed.
          </Empty>
        ) : (
          <Empty
            icon="activity"
            title="Replay the crash, minute by minute"
            action={
              <button className="btn btn-primary" onClick={onStart}>
                <Icon name="play" size={15} /> Run the crash replay
              </button>
            }
          >
            Real BTC mark prices from Delta, 10 October 2025, 23:55 to 04:00 IST. Watch KAVACH nudge, throttle and finally
            flatten Bot B at Riya's day-loss cap, refuse the retry storm at 02:45, while Bot A rides the crash into
            liquidation.
          </Empty>
        )
      ) : (
        <div className="flex flex-col gap-4">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Stat
              label="Bot A · no KAVACH"
              swatch={C.series2}
              value={`Rs ${inr(aPnl)}`}
              badge={
                liquidatedAt ? (
                  <Pill tone="critical" icon="alert">
                    Liquidated {ist(liquidatedAt, true)}
                  </Pill>
                ) : (
                  <span className="muted">direct to the venue</span>
                )
              }
            />
            <Stat label="Bot B · with KAVACH" swatch={C.series1} value={`Rs ${inr(bPnl)}`} badge={last ? <ModePill mode={last.mode} /> : null} />
            <Stat label="Loss avoided" value={`Rs ${inr(Math.max(0, bPnl - aPnl))}`} foot="Bot B against Bot A" />
            <Stat label="Orders KAVACH refused" value={inr(summary?.blocked_orders ?? s1.refused)} foot="Bot B's, each with a reason" />
          </div>

          <div>
            <div className="mb-1 flex flex-wrap items-center gap-x-5 gap-y-1 text-xs">
              <span className="eyebrow">Day P&amp;L, rupees</span>
              <span className="inline-flex items-center gap-2">
                <span className="h-[3px] w-5 rounded" style={{ background: C.series2 }} /> Bot A (no KAVACH)
              </span>
              <span className="inline-flex items-center gap-2">
                <span className="h-[3px] w-5 rounded" style={{ background: C.series1 }} /> Bot B (KAVACH)
              </span>
              {cap ? (
                <span className="inline-flex items-center gap-2">
                  <span className="w-5 border-t-2 border-dashed" style={{ borderColor: C.critical }} /> Riya's day-loss cap, Rs {inr(cap)}
                </span>
              ) : null}
            </div>
            <div style={{ height: 270 }}>
              <ResponsiveContainer>
                <LineChart data={points} margin={{ top: 22, right: 18, bottom: 0, left: 6 }} syncId="s1">
                  <CartesianGrid stroke={C.grid} vertical={false} />
                  <XAxis dataKey="t" tickFormatter={(t: string) => t.slice(0, 5)} tick={axisTick} stroke={C.grid} minTickGap={48} />
                  <YAxis tickFormatter={(v: number) => inr(v)} tick={axisTick} stroke={C.grid} width={72} />
                  <Tooltip {...tooltipStyle} formatter={(v, name) => [`Rs ${inr(Number(v))}`, name]} labelFormatter={(l) => `${l} IST`} />
                  {cap ? <ReferenceLine y={-cap} stroke={C.critical} strokeDasharray="6 5" strokeWidth={1.5} /> : null}
                  {events
                    .filter((e) => e.chart && labelAt(e.ts))
                    .map((e) => (
                      <ReferenceLine
                        key={`${e.chart}-${e.ts}`}
                        x={labelAt(e.ts)}
                        stroke={e.tone === "critical" ? C.critical : C.warning}
                        strokeDasharray="3 4"
                        label={{ value: e.chart, position: "insideTopLeft", fill: C.text2, fontSize: 11, offset: 6 }}
                      />
                    ))}
                  <Line type="monotone" dataKey="a" name="Bot A (no KAVACH)" stroke={C.series2} strokeWidth={2.2} dot={false} isAnimationActive={false} />
                  <Line type="monotone" dataKey="b" name="Bot B (KAVACH)" stroke={C.series1} strokeWidth={2.2} dot={false} isAnimationActive={false} />
                  {liquidation ? (
                    <ReferenceDot x={liquidation.t} y={liquidation.a} r={7} fill={C.critical} stroke={C.text} strokeWidth={2} label={{ value: "liquidated", fill: C.text, position: "top", fontSize: 12 }} />
                  ) : null}
                </LineChart>
              </ResponsiveContainer>
            </div>
            <div className="eyebrow mt-2 mb-1">Net delta, BTC (short options and the perp hedge)</div>
            <div style={{ height: 96 }}>
              <ResponsiveContainer>
                <LineChart data={points} margin={{ top: 4, right: 18, bottom: 0, left: 6 }} syncId="s1">
                  <CartesianGrid stroke={C.grid} vertical={false} />
                  <XAxis dataKey="t" tickFormatter={(t: string) => t.slice(0, 5)} tick={axisTick} stroke={C.grid} minTickGap={48} hide />
                  <YAxis tick={axisTick} stroke={C.grid} width={72} tickCount={3} />
                  <Tooltip {...tooltipStyle} formatter={(v, name) => [`${Number(v).toFixed(3)} BTC`, name]} labelFormatter={(l) => `${l} IST`} />
                  <ReferenceLine y={0} stroke="#2f3c5e" />
                  <Line type="stepAfter" dataKey="aDelta" name="Bot A net delta" stroke={C.series2} strokeWidth={1.8} dot={false} isAnimationActive={false} />
                  <Line type="stepAfter" dataKey="bDelta" name="Bot B net delta" stroke={C.series1} strokeWidth={1.8} dot={false} isAnimationActive={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>

          {events.length ? (
            <ol className="grid grid-cols-1 gap-x-6 gap-y-2.5 md:grid-cols-2">
              {events.map((e) => (
                <li key={`${e.title}-${e.ts}`} className="appear flex items-start gap-3">
                  <span className="mt-0.5 grid h-7 w-7 flex-none place-items-center rounded-full border" style={{ color: TONE_COLOUR[e.tone], borderColor: TONE_COLOUR[e.tone], background: "var(--surface-2)" }}>
                    <Icon name={e.icon} size={14} />
                  </span>
                  <div className="min-w-0 text-sm leading-snug">
                    <div>
                      <span className="faint mr-2 font-semibold tabular-nums">{ist(e.ts, true)}</span>
                      <b>{e.title}</b>
                    </div>
                    <div className="muted text-[0.8rem]">{e.detail}</div>
                  </div>
                </li>
              ))}
            </ol>
          ) : null}
          <div className="faint flex flex-wrap gap-x-4 text-[0.74rem]">
            {s1.config ? <span>Each account starts with Rs {inr(s1.config.capital_inr)}</span> : null}
            <span>Real BTC mark prices from Delta's public candles</span>
            <span>Option prices are modelled (Black-76, scripted implied volatility)</span>
          </div>
        </div>
      )}
    </Card>
  );
});
