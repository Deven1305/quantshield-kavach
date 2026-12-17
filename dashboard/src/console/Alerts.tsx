// Every alert KAVACH raised, and the actions waiting for the owner's 2FA.
import { ist, postJSON } from "../api";
import { AlertsPanel } from "../components/AlertsPanel";
import { CodeAction } from "../components/CodeAction";
import { Guard } from "../components/Guard";
import { Icon } from "../components/icons";
import { Card, Empty, Pill } from "../components/ui";
import { useLive } from "../live";
import { ACTIONS } from "./bits";

export function Alerts() {
  const { state, approvals, status, refresh } = useLive();
  const pending = approvals.filter((a) => a.status === "pending");
  return (
    <div className="grid grid-cols-12 gap-4">
      <div className="col-span-12 flex flex-col gap-4 xl:col-span-7">
        <Card icon="lock" title="Waiting for your 2FA" subtitle="Actions KAVACH held until the owner approves them with the authenticator code." right={<Pill tone={pending.length ? "warning" : "good"}>{pending.length} pending</Pill>} bodyClassName="">
          {pending.length === 0 ? (
            <Empty icon="checkCircle" title="Nothing waiting">
              A close-all of every position, for example, waits here until you approve it.
            </Empty>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Held at</th>
                  <th>Key</th>
                  <th>Action</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {pending.map((a) => (
                  <tr key={a.id}>
                    <td className="mono faint">{ist(a.created_at, true)}</td>
                    <td className="font-semibold">{a.principal}</td>
                    <td>
                      {ACTIONS[a.action] ?? a.action} <span className="faint">{a.symbol}</span>
                    </td>
                    <td className="text-right">
                      <span className="inline-flex items-center gap-2">
                        <CodeAction
                          label="Approve"
                          onSubmit={async (code) => {
                            const r = await postJSON(`/kavach/approvals/${a.id}`, { code, approve: true });
                            refresh();
                            return r.status === 200 ? "approved and sent" : `refused: ${r.data?.error?.message ?? r.data?.error?.code ?? r.status}`;
                          }}
                        />
                        <button
                          className="btn btn-sm"
                          onClick={async () => {
                            await postJSON(`/kavach/approvals/${a.id}`, { approve: false });
                            refresh();
                          }}
                        >
                          Reject
                        </button>
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
        <Card icon="bell" title="Alert history" subtitle="Every alert with the numbers that caused it, newest first." bodyClassName="">
          {state.alerts.length === 0 ? (
            <Empty icon="bell" title="No alerts yet">
              KAVACH alerts the owner when a key moves up the safety ladder, a close-all waits for 2FA, a strategy breaks its mandate, or keys like it trip together.
            </Empty>
          ) : (
            <div className="max-h-[520px] overflow-y-auto">
              <table className="table">
                <thead>
                  <tr>
                    <th>Time (IST)</th>
                    <th>Kind</th>
                    <th>Key</th>
                    <th>Message</th>
                  </tr>
                </thead>
                <tbody>
                  {[...state.alerts].reverse().map((a) => (
                    <tr key={a._seq}>
                      <td className="mono faint align-top">{ist(a.ts ?? 0, true)}</td>
                      <td className="align-top">
                        <span className="code-chip">{a.kind}</span>
                        {a.scenario ? <span className="faint ml-1 text-xs">replay</span> : null}
                      </td>
                      <td className="align-top font-semibold">{a.key}</td>
                      <td className="wrap text-[0.84rem] leading-snug">{a.text}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>
      <div className="col-span-12 flex flex-col gap-4 xl:col-span-5">
        <Guard name="Owner alerts">
          <AlertsPanel alerts={state.alerts} />
        </Guard>
        <Card icon="news" title="Alert channel" subtitle="Where KAVACH sends alerts.">
          <div className="flex items-center gap-3">
            <span className="grid h-10 w-10 place-items-center rounded-xl bg-[var(--surface-3)] text-[var(--brand)]">
              <Icon name="terminal" size={19} />
            </span>
            <div>
              <div className="font-bold">This console</div>
              <div className="faint text-[0.8rem]">Language: {status?.alerts?.lang ?? "–"}</div>
            </div>
            <Pill tone="good" icon="check">
              live
            </Pill>
          </div>
          <p className="muted mt-3 text-[0.82rem] leading-relaxed">
            Every alert shows here the moment KAVACH raises it, with the numbers that caused it. A paused key comes back
            only with the owner's 2FA code.
          </p>
        </Card>
      </div>
    </div>
  );
}
