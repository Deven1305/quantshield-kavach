// Every decision the gate made, filterable, with a drawer that explains one decision in plain words.
import { useMemo, useState } from "react";
import { ist, ms } from "../api";
import { Icon } from "../components/icons";
import { Card, Empty, Pill } from "../components/ui";
import { useLive } from "../live";
import { REASONS } from "../reasons";
import type { Row } from "../store";
import { ACTIONS, CopyText, keyLabel, Outcome, ReasonChips, SideText } from "./bits";

type Filter = "all" | "allow" | "deny" | "hold";

function laneLine(reason: string, d: Row, lane: Row | undefined): string | null {
  if (reason === "PRICE_OUTSIDE_COLLAR" && d.price_dev_bps) {
    return `limit ${d.limit_price}: ${(d.price_dev_bps / 100).toFixed(2)}% through the mark; the collar allows ${(d.collar_bps ?? 0) / 100}%`;
  }
  if (!lane) return null;
  switch (reason) {
    case "SIZE_ABOVE_LANE":
      return `asked ${d.size} contracts; lane allows at most ${lane.max_size}`;
    case "LEVERAGE_ABOVE_LANE":
      return `asked ${(d.leverage_x100 ?? 0) / 100}x; lane allows at most ${lane.max_leverage_x100 / 100}x`;
    case "PACE_ABOVE_LANE":
      return `lane allows ${lane.max_pace_1m} orders a minute`;
    case "SYMBOL_NOT_IN_LANE":
      return `lane trades ${lane.allowed_underlyings?.join(", ")} only`;
    case "DELTA_ABOVE_LANE":
      return `net delta cap ${lane.max_net_delta_milli / 1000} BTC`;
    case "DAY_LOSS_CAP":
      return `day-loss cap ₹${lane.day_loss_cap_inr?.toLocaleString("en-IN")}`;
    default:
      return null;
  }
}

function Detail({ d, onClose }: { d: Row; onClose: () => void }) {
  const { keys } = useLive();
  const lane = keys.find((k) => k.id === d.principal)?.lane;
  const tone = d.decision === "allow" ? "good" : d.decision === "hold" ? "warning" : "critical";
  return (
    <>
      <div className="scrim" onClick={onClose} />
      <aside className="drawer" role="dialog" aria-label="Decision details">
        <header className="flex items-center justify-between border-b border-[var(--line)] px-5 py-4">
          <div>
            <div className="eyebrow">Decision</div>
            <h3 className="text-lg font-bold">
              {ACTIONS[d.action] ?? d.action} · {d.symbol}
            </h3>
          </div>
          <button className="btn btn-sm" onClick={onClose} aria-label="Close">
            <Icon name="x" size={15} />
          </button>
        </header>
        <div className="flex flex-col gap-4 overflow-y-auto px-5 py-4">
          <div className="result" data-tone={tone}>
            <div className="flex items-center gap-2 font-bold">
              <Outcome d={d} />
              <span className="faint mono text-xs">{ist(d.ts, true)} IST</span>
            </div>
            <p className="mt-2 text-sm leading-relaxed">
              {d.decision === "allow"
                ? d.delta_order_id
                  ? `Sent to ${d.venue}. The exchange accepted it as order ${d.delta_order_id}.`
                  : `Sent to ${d.venue}${d.upstream_status ? ` (it answered HTTP ${d.upstream_status})` : ""}.`
                : d.decision === "hold"
                  ? "Held until the owner approves it with a 2FA code (Alerts & approvals)."
                  : "Refused before it reached the exchange. The bot got HTTP 403 KAVACH_BLOCKED with these reasons."}
            </p>
          </div>
          {d.reasons?.length ? (
            <div className="flex flex-col gap-2.5">
              <div className="eyebrow">Why</div>
              {d.reasons.map((r: string) => {
                const info = REASONS[r];
                const extra = laneLine(r, d, lane);
                return (
                  <div key={r} className="rounded-xl border border-[var(--line)] bg-[rgba(11,18,34,0.6)] p-3">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-bold">{info?.label ?? r}</span>
                      <span className="code-chip">{r}</span>
                    </div>
                    {info ? <p className="muted mt-1 text-[0.84rem] leading-snug">{info.why}</p> : null}
                    {extra ? <p className="mt-1 text-[0.82rem] font-semibold text-[#ffc7a3]">{extra}</p> : null}
                    {info ? <div className="faint mt-1.5 text-[0.72rem]">Control: {info.control}</div> : null}
                  </div>
                );
              })}
            </div>
          ) : null}
          <dl className="grid grid-cols-[9rem_1fr] gap-x-3 gap-y-2 text-[0.86rem]">
            <dt className="faint">Key</dt>
            <dd className="font-semibold">
              {keyLabel(keys, d.principal)} <span className="faint mono text-xs">{d.principal}</span>
            </dd>
            <dt className="faint">Order</dt>
            <dd>
              <SideText side={d.side} size={d.size} /> {d.symbol}
              {d.leverage_x100 ? <span className="faint"> · {d.leverage_x100 / 100}x</span> : null}
            </dd>
            <dt className="faint">Risk-reducing</dt>
            <dd>{d.risk_reducing ? "yes: it shrinks the key's risk, so lane limits do not apply" : "no"}</dd>
            <dt className="faint">Key level</dt>
            <dd>
              {d.lane_mode || "NORMAL"} <span className="faint">· lane v{d.lane_version}</span>
            </dd>
            <dt className="faint">Cedar policy</dt>
            <dd className="mono">{ms(d.cedar_us)} ms</dd>
            <dt className="faint">All of KAVACH</dt>
            <dd className="mono">{ms(d.kavach_overhead_us)} ms</dd>
            <dt className="faint">Exchange round trip</dt>
            <dd className="mono">{d.upstream_ms !== null && d.upstream_ms !== undefined ? `${d.upstream_ms} ms` : "–"}</dd>
            <dt className="faint">Fail-safe</dt>
            <dd>{d.fail_safe ? "yes: KAVACH could not judge the risk" : "no"}</dd>
            {d.client_order_id ? (
              <>
                <dt className="faint">Client order id</dt>
                <dd className="mono text-xs">{d.client_order_id}</dd>
              </>
            ) : null}
            {d.delta_order_id ? (
              <>
                <dt className="faint">Exchange order id</dt>
                <dd className="flex items-center gap-2">
                  <span className="mono">{d.delta_order_id}</span> <CopyText text={String(d.delta_order_id)} />
                </dd>
              </>
            ) : null}
          </dl>
        </div>
      </aside>
    </>
  );
}

export function Activity() {
  const { state, keys } = useLive();
  const [filter, setFilter] = useState<Filter>("all");
  const [key, setKey] = useState("all");
  const [query, setQuery] = useState("");
  const [replays, setReplays] = useState(false);
  const [open, setOpen] = useState<Row | null>(null);
  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    return state.decisions.filter(
      (d) =>
        (replays || !d._replay) &&
        (filter === "all" || d.decision === filter) &&
        (key === "all" || d.principal === key) &&
        (!q || `${d.symbol} ${d.delta_order_id ?? ""} ${d.client_order_id ?? ""} ${(d.reasons ?? []).join(" ")}`.toLowerCase().includes(q)),
    );
  }, [state.decisions, filter, key, query, replays]);
  const counts = useMemo(() => {
    const live = state.decisions.filter((d) => replays || !d._replay);
    return {
      all: live.length,
      allow: live.filter((d) => d.decision === "allow").length,
      deny: live.filter((d) => d.decision === "deny").length,
      hold: live.filter((d) => d.decision === "hold").length,
    };
  }, [state.decisions, replays]);

  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        <div className="seg" role="group" aria-label="Decision">
          {(
            [
              ["all", "All"],
              ["allow", "Allowed"],
              ["deny", "Blocked"],
              ["hold", "Held"],
            ] as [Filter, string][]
          ).map(([value, label]) => (
            <button key={value} aria-pressed={filter === value} onClick={() => setFilter(value)}>
              {label} <span className="faint tabular-nums">{counts[value]}</span>
            </button>
          ))}
        </div>
        <select className="field max-w-[220px]" value={key} onChange={(e) => setKey(e.target.value)} aria-label="Key">
          <option value="all">All keys</option>
          {keys.map((k) => (
            <option key={k.id} value={k.id}>
              {k.label}
            </option>
          ))}
        </select>
        <input className="field max-w-[280px]" placeholder="Search symbol, order id, reason" value={query} onChange={(e) => setQuery(e.target.value)} />
        <label className="muted ml-auto inline-flex items-center gap-2 text-sm">
          <input type="checkbox" checked={replays} onChange={(e) => setReplays(e.target.checked)} /> Include crash-replay orders
        </label>
      </div>
      <Card icon="activity" title="Decisions" subtitle="Newest first. Click a row for the full explanation." right={<Pill tone="brand">{rows.length} shown</Pill>} bodyClassName="">
        {rows.length === 0 ? (
          <Empty icon="layers" title="Nothing to show">
            No decisions match. Orders appear here the moment a bot, the sample desk or the order ticket sends one.
          </Empty>
        ) : (
          <div className="max-h-[68vh] overflow-y-auto">
            <table className="table">
              <thead>
                <tr>
                  <th>Time (IST)</th>
                  <th>Key</th>
                  <th>Action</th>
                  <th>Order</th>
                  <th>Decision</th>
                  <th>Reasons</th>
                  <th className="text-right">Gate</th>
                  <th>Exchange id</th>
                </tr>
              </thead>
              <tbody>
                {rows.slice(0, 300).map((d) => (
                  <tr key={d._seq} className="row-new cursor-pointer" onClick={() => setOpen(d)}>
                    <td className="mono faint">{ist(d.ts, true)}</td>
                    <td>
                      <span className="font-semibold">{d.principal}</span>
                      {d._replay ? <span className="faint ml-1 text-xs">replay</span> : null}
                    </td>
                    <td>{ACTIONS[d.action] ?? d.action}</td>
                    <td>
                      <SideText side={d.side} size={d.size} /> <span className="font-semibold">{d.symbol}</span>
                    </td>
                    <td>
                      <Outcome d={d} />
                    </td>
                    <td>
                      <ReasonChips reasons={d.reasons} />
                    </td>
                    <td className="mono text-right tabular-nums">{ms(d.kavach_overhead_us)} ms</td>
                    <td className="mono faint text-xs">{d.delta_order_id ?? "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {open ? <Detail d={open} onClose={() => setOpen(null)} /> : null}
    </>
  );
}
