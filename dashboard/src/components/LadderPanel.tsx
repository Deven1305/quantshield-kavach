import { memo } from "react";
import { postJSON } from "../api";
import type { Row } from "../store";
import { CodeAction } from "./CodeAction";
import { Icon } from "./icons";
import { Card, ModePill, Rungs } from "./ui";

const STICKY = new Set(["L3_RISK_REDUCING", "L4_FLATTEN", "FROZEN_2FA"]);

/** Every key's rung on the ladder. Raising is automatic; every way back needs the owner's 2FA code. */
export const LadderPanel = memo(function LadderPanel({
  modes,
  approvals,
}: {
  modes: Record<string, { mode: string; cause?: string }>;
  approvals: Row[]; // pending, for the keys other than the agent's (its panel shows its own)
}) {
  const keys = Object.keys(modes).sort();
  return (
    <Card icon="ladder" title="Safety ladder" subtitle="L1 nudge, L2 throttle, L3 risk-reducing only, L4 flatten. Up is automatic; down needs the owner's 2FA.">
      <ul className="flex flex-col divide-y divide-[var(--line)]">
        {keys.map((key) => {
          const info = modes[key];
          return (
            <li key={key} className="flex flex-col gap-1.5 py-2.5 first:pt-0 last:pb-0">
              <div className="flex flex-wrap items-center gap-3">
                <span className="mono w-28 truncate text-[0.86rem] font-semibold">{key}</span>
                <Rungs mode={info.mode} />
                <ModePill mode={info.mode} />
                {STICKY.has(info.mode) ? (
                  <span className="ml-auto">
                    <CodeAction
                      label="Resume (2FA)"
                      onSubmit={async (code) => {
                        const r = await postJSON(`/kavach/keys/${key}/resume`, { code });
                        return r.status === 200 ? "resumed" : `refused: ${r.data?.error?.code ?? r.status}`;
                      }}
                    />
                  </span>
                ) : null}
              </div>
              {info.cause && info.mode !== "NORMAL" ? <div className="muted pl-[7.75rem] text-[0.78rem] leading-snug">{info.cause}</div> : null}
              {approvals
                .filter((a) => a.principal === key)
                .map((a) => (
                  <div key={a.id} className="ml-[7.75rem] flex flex-wrap items-center gap-2 rounded-lg border border-[rgba(251,179,21,0.45)] bg-[rgba(251,179,21,0.07)] px-2.5 py-1.5 text-[0.8rem]">
                    <Icon name="lock" size={14} className="text-[var(--warning)]" />
                    <span>
                      asks to <b>{String(a.action).replace(/([a-z])([A-Z])/g, "$1 $2").toLowerCase()}</b>
                    </span>
                    <span className="ml-auto inline-flex gap-1.5">
                      <CodeAction
                        label="Approve"
                        onSubmit={async (code) => {
                          const r = await postJSON(`/kavach/approvals/${a.id}`, { code, approve: true });
                          return r.status < 300 ? "approved" : `refused: ${r.data?.error?.code ?? r.status}`;
                        }}
                      />
                      <button className="btn btn-sm" onClick={() => void postJSON(`/kavach/approvals/${a.id}`, { approve: false })}>
                        Reject
                      </button>
                    </span>
                  </div>
                ))}
            </li>
          );
        })}
        {keys.length === 0 ? <li className="muted py-2 text-sm">Waiting for the server.</li> : null}
      </ul>
    </Card>
  );
});
