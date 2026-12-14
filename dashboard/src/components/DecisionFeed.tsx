import { memo } from "react";
import { ist } from "../api";
import type { Row } from "../store";
import { Icon } from "./icons";
import { Card, Empty, Pill } from "./ui";

const ACTIONS: Record<string, string> = {
  PlaceOrder: "place order",
  SetLeverage: "set leverage",
  CancelOrder: "cancel",
  CancelAll: "cancel all",
  CloseAllPositions: "close all",
  EditOrder: "edit order",
};

function Outcome({ d }: { d: Row }) {
  if (d.decision === "allow") return <Pill tone="good" icon="check">allowed</Pill>;
  if (d.decision === "hold") return <Pill tone="warning" icon="lock">held for 2FA</Pill>;
  return (
    <Pill tone="critical" icon="ban">
      KAVACH_BLOCKED
    </Pill>
  );
}

/** Every order KAVACH checked, newest first: live ones and, tagged, the crash replay's Bot B. */
export const DecisionFeed = memo(function DecisionFeed({ decisions }: { decisions: Row[] }) {
  const rows = decisions.slice(0, 80);
  return (
    <Card
      icon="layers"
      title="Decision feed"
      subtitle="Every order KAVACH checked, newest first, with the reason codes or the Delta order id."
      right={<span className="faint text-sm tabular-nums">{decisions.length} shown</span>}
      bodyClassName=""
    >
      {rows.length === 0 ? (
        <Empty icon="layers" title="No orders yet">
          Run a scenario, or send orders through the gateway (/v2/orders with a client key).
        </Empty>
      ) : (
        <div className="max-h-[430px] overflow-auto">
          <table className="table">
            <thead>
              <tr>
                <th>Time IST</th>
                <th>Key</th>
                <th>Action</th>
                <th>Symbol</th>
                <th className="text-right">Size</th>
                <th>Decision</th>
                <th>Reasons / Delta order id</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((d) => (
                <tr key={d._seq} className="row-new">
                  <td className="tabular-nums">
                    {ist(d.ts, true)}
                    {d._replay ? <span className="faint ml-1.5 text-[0.66rem] font-bold">REPLAY</span> : null}
                  </td>
                  <td className="mono text-[0.8rem]">{d.principal}</td>
                  <td className="muted">{ACTIONS[d.action] ?? d.action}</td>
                  <td className="font-semibold">{d.symbol}</td>
                  <td className="text-right tabular-nums">
                    {d.size ? (
                      <>
                        <span className="faint mr-1 text-[0.72rem]">{d.side}</span>
                        {d.size}
                      </>
                    ) : (
                      "–"
                    )}
                  </td>
                  <td>
                    <Outcome d={d} />
                  </td>
                  <td className="wrap">
                    {d.decision === "allow" && d.delta_order_id ? (
                      <button
                        className="code-chip inline-flex items-center gap-1.5 hover:border-[var(--brand)]"
                        title="Copy the Delta order id"
                        onClick={() => navigator.clipboard?.writeText(String(d.delta_order_id))}
                      >
                        <Icon name="copy" size={12} />
                        {d.venue === "testnet" ? "Delta " : ""}#{d.delta_order_id}
                      </button>
                    ) : (
                      <span className="flex flex-wrap gap-1">
                        {(d.reasons ?? []).map((r: string) => (
                          <span key={r} className="code-chip">
                            {r}
                          </span>
                        ))}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
});
