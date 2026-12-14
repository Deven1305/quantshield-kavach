import { memo } from "react";
import type { S3 } from "../store";
import { Icon } from "./icons";
import { Card, Empty, Pill, type Tone } from "./ui";

const SUBSCRIBER: Record<string, { label: string; tone: Tone; icon: string; note: string }> = {
  exited: { label: "Exited", tone: "brand", icon: "x", note: "closed the copies with reduce-only orders" },
  following: { label: "Following (2FA)", tone: "warning", icon: "key", note: "chose to follow, confirmed with 2FA" },
  paused: { label: "Paused", tone: "good", icon: "lock", note: "no new copies; open copies kept" },
};

function plain(value: unknown): string {
  return Array.isArray(value) ? value.join(", ") : String(value);
}

function positions(p: Record<string, number> | undefined): string {
  const open = Object.entries(p ?? {}).filter(([, size]) => size !== 0);
  return open.length ? open.map(([symbol, size]) => `${symbol} ${size}`).join(" · ") : "no open position";
}

/** Scenario 3: the copy engine checks each creator order against the strategy's learned mandate. */
export const MarketplacePanel = memo(function MarketplacePanel({ s3, focus, onStart }: { s3: S3; focus: boolean; onStart: () => void }) {
  const r = s3.result;
  const mandate = r?.mandate;
  const breach = r?.breach;
  return (
    <Card
      icon="users"
      title="Scenario 3 · A Marketplace strategy leaves its mandate"
      subtitle="Subscribers have no API key: the copy engine asks KAVACH with the strategy as principal."
      right={
        r ? (
          <Pill tone="good" icon="check">
            Finished
          </Pill>
        ) : s3.running ? (
          <Pill tone="brand" icon="play">
            Running
          </Pill>
        ) : null
      }
      focus={focus}
    >
      {!r ? (
        <Empty
          icon="users"
          title="A BTC trend strategy suddenly goes 20x on a small coin"
          action={
            <button className="btn btn-primary" onClick={onStart} disabled={s3.running}>
              <Icon name="play" size={15} /> Run the Marketplace scenario
            </button>
          }
        >
          KAVACH learned its mandate from 181 trades. Copies pause in a millisecond; each subscriber chooses.
        </Empty>
      ) : (
        <div className="flex flex-col gap-3">
          <div className="rounded-xl border border-[var(--line)] bg-[rgba(11,18,34,0.6)] p-3">
            <div className="flex items-center justify-between">
              <span className="eyebrow">Mandate · {mandate?.strategy}</span>
              <span className="faint text-xs">learned from {mandate?.learned_from}</span>
            </div>
            <div className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1.5 text-sm sm:grid-cols-4">
              <div>
                <div className="faint text-xs">Underlyings</div>
                <b>{plain(mandate?.underlyings)}</b>
              </div>
              <div>
                <div className="faint text-xs">Leverage</div>
                <b>at most {mandate?.max_leverage}</b>
              </div>
              <div>
                <div className="faint text-xs">Size</div>
                <b>up to {mandate?.max_size}</b>
              </div>
              <div>
                <div className="faint text-xs">Holds</div>
                <b>{mandate?.hold_hours}</b>
              </div>
            </div>
          </div>
          {breach ? (
            <div className="appear rounded-xl border border-[rgba(220,60,61,0.55)] bg-[rgba(220,60,61,0.08)] p-3">
              <div className="flex flex-wrap items-center gap-2">
                <Icon name="alert" size={16} className="text-[var(--critical)]" />
                <b className="text-sm">The creator's order breaks the mandate</b>
                {(breach.reasons ?? []).map((reason: string) => (
                  <span key={reason} className="code-chip">
                    {reason}
                  </span>
                ))}
              </div>
              <table className="mt-2 w-full text-sm">
                <tbody>
                  {Object.entries(breach.diff ?? {}).map(([field, change]: [string, any]) => (
                    <tr key={field}>
                      <td className="faint py-0.5 pr-3 capitalize">{field}</td>
                      <td className="py-0.5 pr-2">
                        <span className="muted line-through decoration-[var(--critical)]">{plain(change.mandate)}</span>
                      </td>
                      <td className="py-0.5">
                        <span className="inline-flex items-center gap-1.5 font-bold text-[#ff9a9a]">
                          <Icon name="chevron" size={13} /> {plain(change.order)}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="mt-2 flex flex-wrap gap-2 text-xs">
                <Pill tone="good" icon="bolt">
                  new copies paused in {breach.pause_ms} ms
                </Pill>
                <Pill icon="layers">open copies kept</Pill>
              </div>
            </div>
          ) : null}
          <div>
            <div className="eyebrow mb-1.5">Each subscriber chooses</div>
            <ul className="flex flex-col divide-y divide-[var(--line)] rounded-xl border border-[var(--line)] bg-[rgba(11,18,34,0.6)]">
              {Object.entries(r.subscribers ?? {}).map(([name, info]: [string, any]) => {
                const s = SUBSCRIBER[info.status] ?? { label: info.status, tone: "neutral" as Tone, icon: "user", note: "" };
                return (
                  <li key={name} className="appear flex items-center gap-3 px-3 py-2.5">
                    <span className="grid h-8 w-8 flex-none place-items-center rounded-full bg-[var(--surface-3)]">
                      <Icon name="user" size={15} />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <b className="text-sm">{name}</b>
                        <Pill tone={s.tone} icon={s.icon}>
                          {s.label}
                        </Pill>
                      </div>
                      <div className="muted mt-0.5 text-[0.76rem] leading-snug">
                        {s.note} · <span className="mono">{positions(info.positions)}</span>
                      </div>
                    </div>
                  </li>
                );
              })}
            </ul>
          </div>
        </div>
      )}
    </Card>
  );
});
