import { memo } from "react";
import { postJSON } from "../api";
import { CodeAction } from "./CodeAction";
import { Card, ModePill, Rungs } from "./ui";

const STICKY = new Set(["L3_RISK_REDUCING", "L4_FLATTEN", "FROZEN_2FA"]);

/** Every key's rung on the ladder. Raising is automatic; every way back needs the owner's 2FA code. */
export const LadderPanel = memo(function LadderPanel({ modes }: { modes: Record<string, { mode: string; cause?: string }> }) {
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
            </li>
          );
        })}
        {keys.length === 0 ? <li className="muted py-2 text-sm">Waiting for the server.</li> : null}
      </ul>
    </Card>
  );
});
