// The shared pieces: cards, pills, the ladder's modes, empty states.
import type { ReactNode } from "react";
import { Icon } from "./icons";

export function Card({
  title,
  subtitle,
  icon,
  right,
  children,
  focus = false,
  className = "",
  bodyClassName = "p-4",
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  icon?: string;
  right?: ReactNode;
  children: ReactNode;
  focus?: boolean;
  className?: string;
  bodyClassName?: string;
}) {
  return (
    <section className={`card ${className}`} data-focus={focus}>
      <header className="flex items-start justify-between gap-3 border-b border-[var(--line)] px-4 py-3">
        <div className="flex min-w-0 items-start gap-3">
          {icon ? (
            <span className="mt-0.5 grid h-8 w-8 flex-none place-items-center rounded-lg bg-[var(--surface-3)] text-[var(--brand)]">
              <Icon name={icon} size={18} />
            </span>
          ) : null}
          <div className="min-w-0">
            <h2 className="text-[1.02rem] leading-snug font-bold">{title}</h2>
            {subtitle ? <p className="muted mt-0.5 text-[0.8rem] leading-snug">{subtitle}</p> : null}
          </div>
        </div>
        {right ? <div className="flex flex-none items-center gap-2">{right}</div> : null}
      </header>
      <div className={bodyClassName}>{children}</div>
    </section>
  );
}

export type Tone = "good" | "warning" | "serious" | "critical" | "brand" | "neutral";

export function Pill({ tone = "neutral", icon, children, title }: { tone?: Tone; icon?: string; children: ReactNode; title?: string }) {
  return (
    <span className="pill" data-tone={tone} title={title}>
      {icon ? <Icon name={icon} size={13} /> : null}
      {children}
    </span>
  );
}

export const MODES: Record<string, { label: string; tone: Tone; level: number; icon: string }> = {
  NORMAL: { label: "Normal", tone: "good", level: 0, icon: "checkCircle" },
  L1_NUDGE: { label: "L1 · Nudge", tone: "warning", level: 1, icon: "bell" },
  L2_THROTTLE: { label: "L2 · Throttle", tone: "warning", level: 2, icon: "hourglass" },
  L3_RISK_REDUCING: { label: "L3 · Risk-reducing only", tone: "serious", level: 3, icon: "ban" },
  L4_FLATTEN: { label: "L4 · Flatten", tone: "critical", level: 4, icon: "trendDown" },
  FROZEN_2FA: { label: "Frozen · needs 2FA", tone: "critical", level: 4, icon: "lock" },
};

export function ModePill({ mode }: { mode: string }) {
  const m = MODES[mode] ?? { label: mode, tone: "neutral" as Tone, icon: "shield" };
  return (
    <Pill tone={m.tone} icon={m.icon} title={mode}>
      {m.label}
    </Pill>
  );
}

const RUNG_COLOURS = ["var(--warning)", "var(--warning)", "var(--serious)", "var(--critical)"];

/** The four rungs of the ladder, lit up to the key's level. */
export function Rungs({ mode }: { mode: string }) {
  const level = MODES[mode]?.level ?? 0;
  const frozen = mode === "FROZEN_2FA";
  return (
    <span className="inline-flex items-end gap-[3px]" title={`${MODES[mode]?.label ?? mode}`}>
      {[1, 2, 3, 4].map((rung) => (
        <span
          key={rung}
          className="block w-[7px] rounded-sm"
          style={{
            height: 6 + rung * 4,
            background: frozen ? "var(--critical)" : rung <= level ? RUNG_COLOURS[rung - 1] : "var(--surface-3)",
            opacity: frozen || rung <= level ? 1 : 0.9,
          }}
        />
      ))}
    </span>
  );
}

export function Empty({ icon, title, children, action }: { icon: string; title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 px-6 py-7 text-center">
      <span className="grid h-14 w-14 place-items-center rounded-2xl bg-[var(--surface-3)] text-[var(--brand)]">
        <Icon name={icon} size={28} />
      </span>
      <div className="text-lg font-bold">{title}</div>
      {children ? <p className="muted max-w-xl text-sm leading-relaxed">{children}</p> : null}
      {action}
    </div>
  );
}

export function Stat({
  label,
  value,
  foot,
  swatch,
  badge,
}: {
  label: ReactNode;
  value: ReactNode;
  foot?: ReactNode;
  swatch?: string;
  badge?: ReactNode;
}) {
  return (
    <div className="min-w-0 rounded-xl border border-[var(--line)] bg-[rgba(11,18,34,0.6)] px-4 py-3">
      <div className="eyebrow flex items-center gap-2">
        {swatch ? <span className="h-[3px] w-4 rounded" style={{ background: swatch }} /> : null}
        {label}
      </div>
      <div className="mt-1.5 text-[1.65rem] leading-none font-extrabold tabular-nums">{value}</div>
      {badge || foot ? (
        <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
          {badge}
          {foot ? <span className="muted">{foot}</span> : null}
        </div>
      ) : null}
    </div>
  );
}
