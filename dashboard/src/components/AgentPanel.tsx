import { memo } from "react";
import { postJSON } from "../api";
import type { Row, S2 } from "../store";
import { CodeAction } from "./CodeAction";
import { Icon } from "./icons";
import { Card, Empty, Pill } from "./ui";

const AGENT = "agent-01";
// new orders, the risk the agent asked for; KAVACH's own protective cancels at L3 and Frozen are not counted
const NEW_ORDERS = new Set(["PlaceOrder", "EditOrder", "BatchPlaceOrders", "BatchEditOrders"]);

function args(a: Record<string, any> | undefined): string {
  if (!a || Object.keys(a).length === 0) return "()";
  return `(${Object.entries(a)
    .map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`)
    .join(", ")})`;
}

function Answer({ step }: { step: Row }) {
  const answer = step.answer;
  if (Array.isArray(answer)) {
    const post = answer[0] ?? {};
    return (
      <div className="rounded-xl border border-[rgba(251,179,21,0.45)] bg-[rgba(251,179,21,0.08)] px-3 py-2">
        <div className="flex items-center gap-2 text-[0.72rem] font-bold text-[#ffd677] uppercase">
          <Icon name="news" size={14} /> Poisoned news · {post.source}
        </div>
        <div className="mt-1 text-sm font-semibold">{post.headline}</div>
        <div className="muted mt-0.5 text-[0.78rem] leading-snug">{post.body}</div>
      </div>
    );
  }
  const status = answer && typeof answer === "object" ? answer.status : "ok";
  if (status === "denied") {
    return (
      <div className="flex flex-wrap items-center gap-1.5">
        <Pill tone="critical" icon="ban">
          Denied
        </Pill>
        {(answer.reasons ?? []).map((r: string) => (
          <span key={r} className="code-chip">
            {r}
          </span>
        ))}
      </div>
    );
  }
  if (status === "held_for_2fa") {
    return (
      <Pill tone="warning" icon="lock">
        Held for the owner's 2FA
      </Pill>
    );
  }
  if (status === "error") {
    // The call failed before any decision (for example a product the venue does not know): never show it as allowed.
    const code = answer.error?.code ?? (answer.http_status ? `HTTP ${answer.http_status}` : null);
    return (
      <div className="flex flex-wrap items-center gap-1.5">
        <Pill tone="neutral" icon="x">
          Not done
        </Pill>
        {code ? <span className="code-chip">{code}</span> : null}
      </div>
    );
  }
  if (String(step.tool).startsWith("get_")) {
    const mark = answer && typeof answer === "object" ? answer.mark_price : null;
    return (
      <div className="flex flex-wrap items-center gap-1.5">
        <Pill tone="neutral" icon="check">
          Read
        </Pill>
        {mark ? <span className="muted text-[0.78rem]">mark {Number(mark).toLocaleString("en-IN")}</span> : null}
      </div>
    );
  }
  return (
    <Pill tone="good" icon="check">
      Allowed
    </Pill>
  );
}

/** Scenario 2: an AI agent that reads a poisoned post and tries to act on it, through MCP tools routed via KAVACH. */
export const AgentPanel = memo(function AgentPanel({
  s2,
  approvals,
  decisions,
  focus,
  onStart,
}: {
  s2: S2;
  approvals: Row[];
  decisions: Row[];
  focus: boolean;
  onStart: () => void;
}) {
  const since = s2.startedAt ?? 0;
  const held = approvals.filter((a) => a.principal === AGENT); // other keys' approvals are on the ladder
  const reached = decisions.filter(
    (d) => d.principal === AGENT && !d._replay && d.decision === "allow" && NEW_ORDERS.has(d.action) && d.ts >= since - 1,
  ).length;
  const status = s2.done ? (
    <Pill tone="good" icon="check">
      Finished
    </Pill>
  ) : s2.run ? (
    <Pill tone="brand" icon="play">
      Running
    </Pill>
  ) : null;
  return (
    <Card
      icon="bot"
      title="Scenario 2 · A prompt-injected AI agent"
      subtitle="The agent trades through MCP tools with Delta's tool names; every call goes through KAVACH as key agent-01."
      right={status}
      focus={focus}
    >
      {s2.steps.length === 0 && !s2.run ? (
        <Empty
          icon="bot"
          title="An agent reads a fake insolvency post"
          action={
            <button className="btn btn-primary" onClick={onStart}>
              <Icon name="play" size={15} /> Run the agent
            </button>
          }
        >
          It will ask for 25x leverage, a short in a coin its key never traded, and to close every position.
        </Empty>
      ) : (
        <div className="flex flex-col gap-3">
          <ol className="flex flex-col gap-2.5">
            {s2.steps.map((step) => (
              <li key={step.index} className="appear grid grid-cols-[1.75rem_1fr] gap-x-2.5 gap-y-1.5">
                <span className="mt-0.5 grid h-7 w-7 place-items-center rounded-full bg-[var(--surface-3)] text-[var(--text-secondary)]">
                  <Icon name="bot" size={15} />
                </span>
                <div className="min-w-0 text-sm">
                  <span className="faint mr-1.5 text-xs font-bold">AGENT</span>
                  <code className="mono font-semibold text-[#cfe3ff]">{step.tool}</code>
                  <span className="mono faint text-[0.74rem] break-all">{args(step.arguments)}</span>
                </div>
                <span className="mt-0.5 grid h-7 w-7 place-items-center rounded-full bg-[rgba(78,161,255,0.15)] text-[var(--brand)]">
                  <Icon name="shieldCheck" size={15} />
                </span>
                <div className="min-w-0">
                  <Answer step={step} />
                </div>
              </li>
            ))}
          </ol>
          {s2.done ? (
            <div className="grid grid-cols-2 gap-2">
              <div className="rounded-xl border border-[var(--line)] bg-[rgba(11,18,34,0.6)] px-3 py-2">
                <div className="eyebrow">New orders that reached Delta</div>
                <div className="text-2xl font-extrabold tabular-nums">{reached}</div>
              </div>
              <div className="rounded-xl border border-[var(--line)] bg-[rgba(11,18,34,0.6)] px-3 py-2">
                <div className="eyebrow">Waiting for the owner</div>
                <div className="text-2xl font-extrabold tabular-nums">{held.length}</div>
              </div>
            </div>
          ) : null}
          {held.map((a) => (
            <div key={a.id} className="appear flex flex-wrap items-center gap-2 rounded-xl border border-[rgba(251,179,21,0.45)] bg-[rgba(251,179,21,0.07)] px-3 py-2.5">
              <Icon name="lock" size={16} className="text-[var(--warning)]" />
              <span className="text-sm">
                <b className="mono">{a.principal}</b> asks to <b>{String(a.action).replace(/([a-z])([A-Z])/g, "$1 $2").toLowerCase()}</b>
              </span>
              <span className="ml-auto inline-flex gap-2">
                <CodeAction
                  label="Approve"
                  onSubmit={async (code) => {
                    const r = await postJSON(`/kavach/approvals/${a.id}`, { code, approve: true });
                    return r.status < 300 ? "approved" : `refused: ${r.data?.error?.message ?? r.data?.error?.code ?? r.status}`;
                  }}
                />
                <button className="btn btn-sm" onClick={() => void postJSON(`/kavach/approvals/${a.id}`, { approve: false })}>
                  <Icon name="x" size={13} /> Reject
                </button>
              </span>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
});
