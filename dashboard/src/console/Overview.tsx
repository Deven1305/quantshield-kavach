// The first screen: the account, what KAVACH checked and refused, every key's state, the market, and alerts.
import { useMemo } from "react";
import { ist, ms, pct, price, rupees, usd } from "../api";
import { Icon } from "../components/icons";
import { Card, Empty, ModePill } from "../components/ui";
import { useLive, useModes } from "../live";
import { REASONS, reasonLabel } from "../reasons";
import { go } from "../router";
import { ACTIONS, Kpi, Outcome, ReasonChips, SideText, Sparkline } from "./bits";

function AccountKpi() {
  const { account, status } = useLive();
  if (!account?.available) {
    return <Kpi icon="wallet" label="Account" value="–" foot="no exchange account in dry run" tone="neutral" onClick={() => go("/app/portfolio")} />;
  }
  const equity = account.equity_usd ?? account.balance_usd;
  const rate = account.inr_per_usd ?? status?.inr_per_usd ?? 85;
  const pnl = account.unrealized_usd ?? 0;
  return (
    <Kpi
      icon="wallet"
      label={account.venue === "paper" ? "Paper equity" : "Testnet balance"}
      value={usd(equity)}
      foot={
        <>
          {rupees(equity * rate)} · unrealized <span className={pnl >= 0 ? "up" : "down"}>{usd(pnl, { sign: true })}</span>
        </>
      }
      onClick={() => go("/app/portfolio")}
    />
  );
}

export function Overview() {
  const { state, keys } = useLive();
  const modes = useModes();
  const metrics = state.metrics ?? {};
  const outcomes = metrics.outcomes ?? { allowed: state.counts.allow, denied: state.counts.deny, held: state.counts.hold };
  const checked = (outcomes.allowed ?? 0) + (outcomes.denied ?? 0) + (outcomes.held ?? 0);
  const reasons: Record<string, number> = metrics.reasons ?? state.reasons;
  const topReasons = Object.entries(reasons)
    .filter(([r]) => r !== "CLOSE_ALL_NEEDS_2FA")
    .sort((a, b) => b[1] - a[1]);
  const restricted = keys.filter((k) => (modes[k.id] ?? "NORMAL") !== "NORMAL");
  const live = state.decisions.filter((d) => !d._replay).slice(0, 9);
  const age = state.market?.age_seconds;
  const pricesOk = age !== null && age !== undefined && age < 6;
  const blockedShare = checked ? Math.round(((outcomes.denied ?? 0) / checked) * 100) : 0;
  const maxReason = topReasons[0]?.[1] ?? 1;
  const quotes = (state.market?.quotes ?? []).slice(0, 6);

  return (
    <>
      <div className="grid grid-cols-2 gap-4 md:grid-cols-3 2xl:grid-cols-6">
        <AccountKpi />
        <Kpi icon="layers" label="Orders checked" value={checked.toLocaleString("en-IN")} foot={`${(outcomes.allowed ?? 0).toLocaleString("en-IN")} allowed · ${outcomes.held ?? 0} held`} onClick={() => go("/app/activity")} />
        <Kpi
          icon="ban"
          label="Blocked by KAVACH"
          value={(outcomes.denied ?? 0).toLocaleString("en-IN")}
          foot={topReasons.length ? `${blockedShare}% · mostly ${reasonLabel(topReasons[0][0]).toLowerCase()}` : "nothing refused yet"}
          tone="critical"
          onClick={() => go("/app/activity")}
        />
        <Kpi
          icon="shieldCheck"
          label="Keys protected"
          value={keys.length}
          foot={restricted.length ? `${restricted.length} restricted by the ladder` : "all in their normal lane"}
          tone={restricted.length ? "serious" : "good"}
          onClick={() => go("/app/bots")}
        />
        <Kpi icon="timer" label="Gate latency p99" value={`${ms(metrics.kavach_overhead_us?.p99)} ms`} foot={`Cedar policy p99 ${ms(metrics.cedar_us?.p99)} ms`} onClick={() => go("/app/system")} />
        <Kpi
          icon="pulse"
          label="Live prices"
          value={state.market?.source ? (pricesOk ? "Streaming" : "Delayed") : "Offline"}
          foot={state.market?.source ? `${state.market.source} · ${age ?? "–"} s old` : "dry run: fixed prices"}
          tone={state.market?.source ? (pricesOk ? "good" : "warning") : "neutral"}
          onClick={() => go("/app/markets")}
        />
      </div>

      <div className="grid grid-cols-12 gap-4">
        <Card
          className="col-span-12 xl:col-span-8"
          icon="activity"
          title="Live order flow"
          subtitle="Each order checked in about a millisecond, before it reaches Delta."
          right={
            <button className="btn btn-sm" onClick={() => go("/app/activity")}>
              All activity <Icon name="arrowRight" size={13} />
            </button>
          }
          bodyClassName=""
        >
          {live.length === 0 ? (
            <Empty icon="bot" title="No live orders yet" action={<button className="btn btn-primary" onClick={() => go("/app/bots")}><Icon name="play" size={15} /> Start the sample desk</button>}>
              Connect a bot (point it at KAVACH instead of Delta), start the sample desk, or send an order from the ticket.
            </Empty>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Key</th>
                  <th>Order</th>
                  <th>Decision</th>
                  <th>Why</th>
                  <th className="text-right">Gate</th>
                </tr>
              </thead>
              <tbody>
                {live.map((d) => (
                  <tr key={d._seq} className="row-new cursor-pointer" onClick={() => go("/app/activity")}>
                    <td className="mono faint">{ist(d.ts, true)}</td>
                    <td className="font-semibold">{d.principal}</td>
                    <td>
                      {d.action === "PlaceOrder" || d.action === "EditOrder" ? <SideText side={d.side} size={d.size} /> : <span className="faint">{ACTIONS[d.action] ?? d.action}</span>}{" "}
                      <span className="font-semibold">{d.symbol}</span>
                    </td>
                    <td>
                      <Outcome d={d} />
                    </td>
                    <td>{d.decision === "allow" ? <span className="faint mono text-xs">{d.delta_order_id ? `#${d.delta_order_id}` : ""}</span> : <ReasonChips reasons={d.reasons} max={2} />}</td>
                    <td className="mono text-right tabular-nums">{ms(d.kavach_overhead_us)} ms</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>

        <Card
          className="col-span-12 xl:col-span-4"
          icon="candles"
          title="Market"
          subtitle={state.market?.source ?? "No live market on this server"}
          right={
            <button className="btn btn-sm" onClick={() => go("/app/markets")}>
              Markets <Icon name="arrowRight" size={13} />
            </button>
          }
          bodyClassName="px-4 py-2"
        >
          {quotes.length === 0 ? (
            <Empty icon="candles" title="Prices offline">
              Run the server with KAVACH_VENUE=paper (live Delta India prices) or on testnet.
            </Empty>
          ) : (
            <div className="flex flex-col divide-y divide-[var(--line)]">
              {quotes.map((q) => (
                <div key={q.symbol} className="flex items-center gap-3 py-2">
                  <div className="w-16 font-bold">{q.symbol.replace("USD", "")}</div>
                  <Sparkline values={state.marks[q.symbol] ?? []} width={90} height={28} />
                  <div className="ml-auto text-right">
                    <div className="font-bold tabular-nums">{price(q.mark)}</div>
                    <div className={`text-xs font-semibold tabular-nums ${(q.change_24h_pct ?? 0) >= 0 ? "up" : "down"}`}>{pct(q.change_24h_pct)}</div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card
          className="col-span-12 lg:col-span-7"
          icon="bot"
          title="Bots & keys"
          subtitle="Each key's safety level and how far it is from its limits."
          right={
            <button className="btn btn-sm" onClick={() => go("/app/bots")}>
              Manage <Icon name="arrowRight" size={13} />
            </button>
          }
          bodyClassName=""
        >
          <table className="table">
            <thead>
              <tr>
                <th>Key</th>
                <th>Safety level</th>
                <th className="text-right">Day P&amp;L</th>
                <th className="text-right">Net delta</th>
                <th className="text-right">Orders/min</th>
              </tr>
            </thead>
            <tbody>
              {keys.map((k) => {
                const s = state.keyState[k.id] ?? {};
                const pnl = s.day_pnl_inr ?? 0;
                return (
                  <tr key={k.id} className="cursor-pointer" onClick={() => go("/app/bots")}>
                    <td>
                      <div className="font-semibold">{k.label}</div>
                      <div className="faint mono text-[0.72rem]">{k.id}</div>
                    </td>
                    <td>
                      <ModePill mode={modes[k.id] ?? "NORMAL"} />
                    </td>
                    <td className={`text-right font-semibold tabular-nums ${pnl > 0 ? "up" : pnl < 0 ? "down" : ""}`}>{rupees(pnl, true)}</td>
                    <td className="text-right tabular-nums">{s.net_delta_btc !== undefined ? `${Number(s.net_delta_btc).toFixed(3)} BTC` : "–"}</td>
                    <td className="text-right tabular-nums">
                      {s.pace_1m ?? 0} <span className="faint">/ {k.lane?.max_pace_1m}</span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Card>

        <Card className="col-span-12 lg:col-span-5" icon="ban" title="Why orders were refused" subtitle="Reason codes from the gate, in plain words." bodyClassName="px-4 py-3">
          {topReasons.length === 0 ? (
            <Empty icon="shieldCheck" title="Nothing refused yet">
              Every order so far was inside its lane. Try a mistake from Bots &amp; keys to see a refusal.
            </Empty>
          ) : (
            <div className="flex flex-col gap-2.5">
              {topReasons.slice(0, 7).map(([code, count]) => (
                <div key={code} title={REASONS[code]?.why}>
                  <div className="flex items-baseline justify-between gap-3 text-[0.84rem]">
                    <span className="font-semibold">{reasonLabel(code)}</span>
                    <span className="tabular-nums">
                      <b>{count}</b> <span className="faint code-chip ml-1">{code}</span>
                    </span>
                  </div>
                  <div className="bar mt-1">
                    <span style={{ width: `${(count / maxReason) * 100}%`, background: "linear-gradient(90deg, #a3302f, #dc3c3d)" }} />
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>

        <AlertsStrip />
      </div>
    </>
  );
}

function AlertsStrip() {
  const { state } = useLive();
  const recent = useMemo(() => state.alerts.slice(-4).reverse(), [state.alerts]);
  return (
    <Card
      className="col-span-12"
      icon="bell"
      title="Latest alerts"
      subtitle="What the owner's phone received; every number comes from the event log."
      right={
        <button className="btn btn-sm" onClick={() => go("/app/alerts")}>
          All alerts <Icon name="arrowRight" size={13} />
        </button>
      }
      bodyClassName="px-4 py-3"
    >
      {recent.length === 0 ? (
        <p className="muted text-sm">No alerts yet. KAVACH alerts the owner when a key changes level, a close-all waits for 2FA, or a strategy breaks its mandate.</p>
      ) : (
        <div className="grid gap-3 md:grid-cols-2 2xl:grid-cols-4">
          {recent.map((a) => (
            <div key={a._seq} className="rounded-xl border border-[var(--line)] bg-[rgba(11,18,34,0.6)] p-3">
              <div className="flex items-center justify-between gap-2">
                <span className="code-chip">{a.kind}</span>
                <span className="faint mono text-xs">{ist(a.ts ?? 0)}</span>
              </div>
              <p className="mt-2 line-clamp-3 text-[0.84rem] leading-snug">{a.text}</p>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
