// The checks every order passes, where each comes from, and each key's limit for it; the lane card and drift watch.
import { rupees } from "../api";
import { DriftPanel } from "../components/DriftPanel";
import { Guard } from "../components/Guard";
import { LaneCard } from "../components/LaneCard";
import { Card, ModePill } from "../components/ui";
import { useLive, useModes } from "../live";
import { CONTROLS, REASONS } from "../reasons";

function limit(control: string, k: any, ctx: { collar: number | null; heartbeat: any; mode: string }): React.ReactNode {
  const lane = k.lane ?? {};
  switch (control) {
    case "Max order size":
      return `${lane.max_size} contracts`;
    case "Price collar":
      return ctx.collar ? `${ctx.collar / 100}% (perps, futures)` : "off";
    case "Order rate":
      return `${lane.max_pace_1m} a minute`;
    case "Leverage cap":
      return `${(lane.max_leverage_x100 ?? 0) / 100}x`;
    case "Allowed markets":
      return `${(lane.allowed_underlyings ?? []).join(", ")}${lane.perp_hedge_only ? " (perps to hedge)" : ""}`;
    case "Net exposure cap":
      return `${(lane.max_net_delta_milli ?? 0) / 1000} BTC`;
    case "Day-loss cap":
      return rupees(lane.day_loss_cap_inr);
    case "Kill switch":
      return <ModePill mode={ctx.mode} />;
    case "Dead man's switch":
      return ctx.heartbeat ? (ctx.heartbeat.alive ? "alive" : "lapsed") : "on testnet";
    default:
      return "on";
  }
}

export function Guardrails() {
  const { keys, status, ladder, state } = useLive();
  const modes = useModes();
  const ctx = { collar: status?.collar_bps ?? null, heartbeat: ladder.heartbeat };
  return (
    <>
      <Card
        icon="shieldCheck"
        title="Pre-trade controls"
        subtitle="Checked inline on every order by a deterministic Cedar policy, before it reaches the exchange. Limits per key come from its approved lane."
        bodyClassName=""
      >
        <div className="overflow-x-auto">
          <table className="table">
            <thead>
              <tr>
                <th>Control</th>
                <th>What it stops</th>
                <th>Reason code</th>
                {keys.map((k) => (
                  <th key={k.id} className="normal-case">
                    {k.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {CONTROLS.map((c) => (
                <tr key={c.name}>
                  <td className="align-top">
                    <div className="font-bold">{c.name}</div>
                    <div className="faint mt-0.5 text-[0.7rem] whitespace-normal">{c.standard}</div>
                  </td>
                  <td className="wrap muted max-w-[340px] align-top text-[0.82rem]">{c.what}</td>
                  <td className="align-top">{c.reason ? <span className="code-chip" title={REASONS[c.reason]?.why}>{c.reason}</span> : <span className="faint">–</span>}</td>
                  {keys.map((k) => (
                    <td key={k.id} className="align-top text-[0.82rem]">
                      {limit(c.name, k, { ...ctx, mode: modes[k.id] ?? "NORMAL" })}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      <div className="grid grid-cols-12 gap-4">
        <div className="col-span-12 xl:col-span-5">
          <Guard name="Lane card">
            <LaneCard />
          </Guard>
        </div>
        <div className="col-span-12 xl:col-span-7">
          <Guard name="Drift watch">
            <DriftPanel watch={state.watch} />
          </Guard>
        </div>
      </div>
    </>
  );
}
