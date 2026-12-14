// Small pieces the console pages share: KPI tiles, sparklines, usage bars, outcome pills, reason chips.
import { type ReactNode, useState } from "react";
import { Icon } from "../components/icons";
import { Pill, type Tone } from "../components/ui";
import { REASONS, reasonLabel } from "../reasons";
import type { Row } from "../store";

export function Kpi({
  icon,
  label,
  value,
  foot,
  tone = "brand",
  onClick,
}: {
  icon: string;
  label: string;
  value: ReactNode;
  foot?: ReactNode;
  tone?: Tone;
  onClick?: () => void;
}) {
  const accent = {
    brand: "var(--brand)",
    good: "var(--good)",
    warning: "var(--warning)",
    serious: "var(--serious)",
    critical: "var(--critical)",
    neutral: "var(--text-tertiary)",
  }[tone];
  return (
    <div
      className={`card relative overflow-hidden px-4 pt-3.5 pb-3 ${onClick ? "cursor-pointer hover:border-[var(--line-strong)]" : ""}`}
      onClick={onClick}
    >
      <span className="absolute inset-x-0 top-0 h-[3px]" style={{ background: accent }} />
      <div className="flex items-center justify-between gap-2">
        <span className="eyebrow truncate">{label}</span>
        <span className="grid h-7 w-7 flex-none place-items-center rounded-lg" style={{ color: accent, background: "var(--surface-3)" }}>
          <Icon name={icon} size={15} />
        </span>
      </div>
      <div className="mt-1.5 truncate text-[1.6rem] leading-tight font-extrabold tabular-nums">{value}</div>
      {foot ? <div className="muted mt-1.5 truncate text-[0.76rem]">{foot}</div> : null}
    </div>
  );
}

/** A small line of recent values (no axes: the number beside it carries the value). */
export function Sparkline({ values, width = 120, height = 34, tone }: { values: number[]; width?: number; height?: number; tone?: "up" | "down" }) {
  if (values.length < 2) return <svg width={width} height={height} aria-hidden="true" />;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const step = width / (values.length - 1);
  const points = values.map((v, i) => `${(i * step).toFixed(1)},${(height - 3 - ((v - min) / span) * (height - 6)).toFixed(1)}`);
  const rising = tone ? tone === "up" : values.at(-1)! >= values[0];
  const colour = rising ? "#5fd37a" : "#ff7b7b";
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
      <polyline points={points.join(" ")} fill="none" stroke={colour} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

/** Used against a limit: a bar that turns amber at 70% and red at 100%. */
export function Usage({ label, used, limit, format }: { label: string; used: number; limit: number; format: (v: number) => string }) {
  const share = limit > 0 ? Math.min(1, Math.abs(used) / limit) : 0;
  const colour = share >= 1 ? "var(--critical)" : share >= 0.7 ? "var(--warning)" : "var(--brand)";
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2 text-[0.76rem]">
        <span className="faint">{label}</span>
        <span className="font-semibold tabular-nums">
          {format(used)} <span className="faint">/ {format(limit)}</span>
        </span>
      </div>
      <div className="bar mt-1">
        <span style={{ width: `${Math.max(share * 100, used ? 3 : 0)}%`, background: colour }} />
      </div>
    </div>
  );
}

export function Outcome({ d }: { d: Row }) {
  if (d.decision === "allow") {
    const failed = d.upstream_status && d.upstream_status >= 400;
    return failed ? (
      <Pill tone="warning" icon="alert">
        venue refused
      </Pill>
    ) : (
      <Pill tone="good" icon="check">
        allowed
      </Pill>
    );
  }
  if (d.decision === "hold") return <Pill tone="warning" icon="lock">held for 2FA</Pill>;
  return (
    <Pill tone="critical" icon="ban">
      blocked
    </Pill>
  );
}

export function ReasonChips({ reasons, max = 3 }: { reasons: string[]; max?: number }) {
  if (!reasons?.length) return <span className="faint">–</span>;
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      {reasons.slice(0, max).map((r) => (
        <span key={r} className="pill" data-tone="critical" title={`${r}: ${REASONS[r]?.why ?? ""}`}>
          {reasonLabel(r)}
        </span>
      ))}
      {reasons.length > max ? <span className="faint text-xs">+{reasons.length - max}</span> : null}
    </span>
  );
}

export function CopyText({ text, label }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      className="btn btn-sm"
      onClick={() => {
        void navigator.clipboard?.writeText(text);
        setDone(true);
        window.setTimeout(() => setDone(false), 1500);
      }}
      title="Copy"
    >
      <Icon name={done ? "check" : "copy"} size={13} />
      {label ?? (done ? "Copied" : "Copy")}
    </button>
  );
}

export const ACTIONS: Record<string, string> = {
  PlaceOrder: "Place order",
  EditOrder: "Edit order",
  SetLeverage: "Set leverage",
  CancelOrder: "Cancel",
  CancelAll: "Cancel all",
  CloseAllPositions: "Close all",
};

export function SideText({ side, size }: { side?: string; size?: number }) {
  if (!side) return <span className="faint">{size ? size : "–"}</span>;
  return (
    <span className={`font-semibold ${side === "buy" ? "up" : "down"}`}>
      {side === "buy" ? "Buy" : "Sell"} {size ?? ""}
    </span>
  );
}

export function keyLabel(keys: Row[], id: string): string {
  return keys.find((k) => k.id === id)?.label ?? id;
}
