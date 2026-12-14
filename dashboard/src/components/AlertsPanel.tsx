import { memo, useEffect, useRef } from "react";
import { ist } from "../api";
import type { Row } from "../store";
import { Icon } from "./icons";
import { Card } from "./ui";

const KIND: Record<string, string> = {
  l1: "L1 nudge",
  l2: "L2 throttle",
  l3: "L3 risk-reducing only",
  frozen: "key frozen",
  l4: "L4 flatten",
  held: "held for 2FA",
  mandate: "mandate breach",
  herd: "herd warning",
};

/** The owner's phone: every alert as it was sent (Telegram when configured), its numbers taken from the event log. */
export const AlertsPanel = memo(function AlertsPanel({ alerts }: { alerts: Row[] }) {
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    list.current?.scrollTo({ top: list.current.scrollHeight, behavior: "smooth" });
  }, [alerts.length]);
  const channel = alerts.at(-1)?.channel;
  return (
    <Card
      icon="bell"
      title="Owner alerts"
      subtitle="What reaches the owner's phone, in English, Hindi or Hinglish. Every number comes from the event log."
      right={channel ? <span className="faint text-xs font-semibold uppercase">via {channel}</span> : null}
    >
      <div className="mx-auto w-full max-w-[460px] rounded-[26px] border-[5px] border-[#1b2440] bg-[#0a1020] shadow-[0_18px_40px_rgba(0,0,0,0.45)]">
        <div className="flex items-center gap-2.5 rounded-t-[20px] border-b border-[var(--line)] bg-[#121b33] px-4 py-2.5">
          <span className="grid h-8 w-8 place-items-center rounded-full bg-gradient-to-br from-[#4ea1ff] to-[#1f5fb8] text-white">
            <Icon name="shieldCheck" size={17} />
          </span>
          <div className="leading-tight">
            <div className="text-sm font-bold">KAVACH bot</div>
            <div className="faint text-[0.7rem]">{alerts.length ? `${alerts.length} alerts` : "no alerts yet"}</div>
          </div>
        </div>
        <div ref={list} className="flex h-[340px] flex-col gap-2.5 overflow-y-auto px-3 py-3">
          {alerts.length === 0 ? (
            <div className="faint m-auto text-center text-sm">Alerts appear here as KAVACH acts.</div>
          ) : (
            alerts.map((a) => (
              <div key={a._seq} className="appear max-w-[95%]">
                <div className="rounded-2xl rounded-tl-md bg-[#17233f] px-3 py-2 text-[0.84rem] leading-snug shadow-sm">
                  <div className="mb-1 flex items-center gap-2 text-[0.68rem] font-bold tracking-wide uppercase">
                    <span className="text-[var(--brand)]">{KIND[a.kind] ?? a.kind}</span>
                    <span className="faint mono normal-case">{a.key}</span>
                    {a.scenario ? <span className="faint">· replay</span> : null}
                  </div>
                  {a.text}
                  <div className="faint mt-1 text-right text-[0.66rem] tabular-nums">{ist(a.ts)}</div>
                </div>
                {a.buttons?.length ? (
                  <div className="mt-1 grid grid-cols-3 gap-1">
                    {a.buttons.map((b: string) => (
                      <span key={b} className="truncate rounded-lg bg-[#132039] px-1.5 py-1 text-center text-[0.7rem] font-semibold text-[#9cc8ff]">
                        {b}
                      </span>
                    ))}
                  </div>
                ) : null}
              </div>
            ))
          )}
        </div>
      </div>
    </Card>
  );
});
