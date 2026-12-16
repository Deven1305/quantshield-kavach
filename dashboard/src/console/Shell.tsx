// The console's frame: the sidebar (navigation, environment, kill switch), the top bar (live prices, clock, order
// ticket) and the page.
import { type ReactNode, useEffect, useMemo, useState } from "react";
import { ist, pct, postJSON, price } from "../api";
import { Icon } from "../components/icons";
import { useLive, useModes, VENUES } from "../live";
import { go } from "../router";

type NavItem = { path: string; label: string; icon: string; badge?: (ctx: { approvals: number; restricted: number }) => number };

export const NAV: { group: string; items: NavItem[] }[] = [
  {
    group: "Trade safely",
    items: [
      { path: "/app/check", label: "Check an order", icon: "shieldCheck" },
      { path: "/app/overview", label: "Overview", icon: "home" },
    ],
  },
  {
    group: "Monitor",
    items: [
      { path: "/app/activity", label: "Order activity", icon: "activity" },
      { path: "/app/portfolio", label: "Portfolio", icon: "wallet" },
      { path: "/app/markets", label: "Markets", icon: "candles" },
    ],
  },
  {
    group: "Protect",
    items: [
      { path: "/app/bots", label: "Bots & keys", icon: "bot", badge: (c) => c.restricted },
      { path: "/app/guardrails", label: "Guardrails", icon: "sliders" },
      { path: "/app/alerts", label: "Alerts & approvals", icon: "bell", badge: (c) => c.approvals },
    ],
  },
  { group: "For Delta", items: [{ path: "/app/impact", label: "Impact for Delta", icon: "trendUp" }] },
  { group: "Lab", items: [{ path: "/app/simulations", label: "Crash replays", icon: "play" }] },
  { group: "System", items: [{ path: "/app/system", label: "System health", icon: "pulse" }] },
];

export const TITLES: Record<string, { title: string; subtitle: string }> = {
  "/app/check": { title: "Check an order", subtitle: "What the trader does, what KAVACH sees, the decision, why, and the action." },
  "/app/impact": { title: "Impact for Delta", subtitle: "What this prototype measured, and what it means for the exchange." },
  "/app/overview": { title: "Overview", subtitle: "Everything KAVACH is protecting, live." },
  "/app/activity": { title: "Order activity", subtitle: "Every order your bots sent, and what KAVACH decided." },
  "/app/portfolio": { title: "Portfolio", subtitle: "The account behind the keys: equity, positions, orders, fills." },
  "/app/markets": { title: "Markets", subtitle: "Live prices from Delta Exchange India." },
  "/app/bots": { title: "Bots & keys", subtitle: "Every API key and strategy, its lane, and how it is behaving now." },
  "/app/guardrails": { title: "Guardrails", subtitle: "The checks every order passes, and each key's limits." },
  "/app/alerts": { title: "Alerts & approvals", subtitle: "What reached your phone, and what waits for your 2FA." },
  "/app/simulations": { title: "Crash replays", subtitle: "Replay real incidents against KAVACH, offline and deterministic." },
  "/app/system": { title: "System health", subtitle: "Venue, prices, latency and the exchange connection." },
};

export function Logo({ size = 34 }: { size?: number }) {
  return (
    <span
      className="grid flex-none place-items-center rounded-xl text-white"
      style={{ width: size, height: size, background: "linear-gradient(135deg, #4ea1ff, #2a6fc9 55%, #6d5bd0)" }}
    >
      <Icon name="shieldCheck" size={Math.round(size * 0.6)} />
    </span>
  );
}

function Clock() {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return <span className="mono text-[0.85rem] tabular-nums">{ist(now / 1000, true)} IST</span>;
}

function KillSwitch() {
  const { keys, notify, refresh } = useLive();
  const modes = useModes();
  const [confirm, setConfirm] = useState(false);
  const frozen = keys.filter((k) => modes[k.id] === "FROZEN_2FA").length;
  const pauseAll = async () => {
    setConfirm(false);
    const results = await Promise.all(
      keys.map((k) => postJSON(`/kavach/keys/${k.id}/mode`, { mode: "FROZEN_2FA", cause: "owner paused all trading" })),
    );
    const ok = results.filter((r) => r.status === 200).length;
    notify(`Paused ${ok} of ${keys.length} keys: their risky orders are cancelled. Resume each with your 2FA code.`);
    refresh();
  };
  return (
    <>
      <button className="btn btn-danger w-full justify-center" onClick={() => setConfirm(true)} disabled={!keys.length}>
        <Icon name="power" size={16} /> Pause all trading
      </button>
      {frozen ? <div className="faint mt-1.5 text-center text-xs">{frozen} key{frozen > 1 ? "s" : ""} frozen</div> : null}
      {confirm ? (
        <>
          <div className="scrim" onClick={() => setConfirm(false)} />
          <div className="modal p-5" role="dialog" aria-label="Pause all trading">
            <div className="flex items-start gap-3">
              <span className="grid h-10 w-10 flex-none place-items-center rounded-xl bg-[rgba(220,60,61,0.18)] text-[#ff9a9a]">
                <Icon name="power" size={20} />
              </span>
              <div>
                <h3 className="text-lg font-bold">Pause all trading?</h3>
                <p className="muted mt-1 text-sm leading-relaxed">
                  Every key is frozen at once: KAVACH cancels their open orders that add risk and refuses new risk.
                  Orders that only reduce risk still pass. Resuming a key needs your 2FA code.
                </p>
              </div>
            </div>
            <div className="mt-5 flex justify-end gap-2">
              <button className="btn" onClick={() => setConfirm(false)}>
                Cancel
              </button>
              <button className="btn btn-danger" onClick={() => void pauseAll()}>
                <Icon name="power" size={15} /> Pause {keys.length} keys
              </button>
            </div>
          </div>
        </>
      ) : null}
    </>
  );
}

function Sidebar({ path }: { path: string }) {
  const { state, approvals, keys, liveAccount } = useLive();
  const modes = useModes();
  const restricted = keys.filter((k) => (modes[k.id] ?? "NORMAL") !== "NORMAL").length;
  const pending = approvals.filter((a) => a.status === "pending").length;
  const venue = VENUES[state.venue ?? ""] ?? { label: state.venue ?? "Connecting…", detail: "", tone: "neutral" };
  return (
    <aside className="sidebar">
      <a href="#/" className="flex items-center gap-3 px-1 no-underline" title="KAVACH home">
        <Logo />
        <span>
          <span className="block text-[1.12rem] leading-tight font-extrabold tracking-wide text-white">KAVACH</span>
          <span className="faint block text-[0.7rem] font-semibold">Pre-trade safety layer</span>
        </span>
      </a>
      <nav className="flex flex-col gap-4">
        {NAV.map((group) => (
          <div key={group.group} className="nav-group">
            <div className="eyebrow px-3 pb-1">{group.group}</div>
            {group.items.map((item) => {
              const badge = item.badge?.({ approvals: pending, restricted }) ?? 0;
              return (
                <a key={item.path} href={`#${item.path}`} className="nav-item" aria-current={path === item.path ? "page" : undefined}>
                  <Icon name={item.icon} size={17} />
                  {item.label}
                  {badge ? <span className="badge">{badge}</span> : null}
                </a>
              );
            })}
          </div>
        ))}
      </nav>
      <div className="mt-auto flex flex-col gap-3">
        <div className="rounded-xl border border-[var(--line)] bg-[rgba(15,22,41,0.7)] p-3">
          <div className="eyebrow">Environment</div>
          <div className="mt-1.5 flex items-center gap-2 text-[0.88rem] font-bold">
            <span className={`dot ${state.connected ? "live" : ""}`} style={{ background: state.connected ? "var(--good)" : "var(--warning)" }} />
            {venue.label}
          </div>
          <div className="faint mt-0.5 text-[0.74rem] leading-snug">{venue.detail}</div>
          {!state.connected ? <div className="mt-1 text-[0.74rem] font-semibold text-[var(--warning)]">Reconnecting to the server…</div> : null}
          {liveAccount?.available || liveAccount?.error ? (
            /* only once a read-only key is set up: an optional add-on that is off says nothing */
            <div className="mt-1.5 flex items-center gap-1.5 text-[0.72rem]">
              <span className="dot" style={{ background: liveAccount.available ? "var(--good)" : "var(--critical)" }} />
              <span className="faint">{liveAccount.available ? "Your Delta account: read-only" : `Your Delta account: ${liveAccount.error_code ?? liveAccount.error}`}</span>
            </div>
          ) : null}
        </div>
        <KillSwitch />
      </div>
    </aside>
  );
}

function Ticker({ symbols }: { symbols: string[] }) {
  const { state } = useLive();
  const quotes = useMemo(() => new Map((state.market?.quotes ?? []).map((q) => [q.symbol, q])), [state.market]);
  if (!state.market?.quotes?.length) return <span className="faint text-sm">Prices appear when the server follows a live market</span>;
  return (
    <div className="flex min-w-0 items-center gap-2 overflow-hidden">
      {symbols.map((s) => {
        const q = quotes.get(s);
        if (!q) return null;
        const change = q.change_24h_pct ?? 0;
        return (
          <a key={s} href="#/app/markets" className="tick no-underline" title={`${s} mark price, Delta India`}>
            <span className="faint font-bold">{s.replace("USD", "")}</span>
            <span className="font-bold text-white tabular-nums">{price(q.mark)}</span>
            <span className={`text-[0.76rem] font-semibold tabular-nums ${change >= 0 ? "up" : "down"}`}>{pct(change)}</span>
          </a>
        );
      })}
    </div>
  );
}

export function Shell({ path, children }: { path: string; children: ReactNode }) {
  const { openTicket, toast } = useLive();
  const head = TITLES[path] ?? TITLES["/app/overview"];
  return (
    <div className="viz-root shell">
      <Sidebar path={path} />
      <div className="min-w-0">
        <header className="topbar">
          <div className="min-w-0 flex-none">
            <h1 className="text-[1.05rem] leading-tight font-extrabold">{head.title}</h1>
            <p className="faint truncate text-[0.76rem]">{head.subtitle}</p>
          </div>
          <div className="mx-auto min-w-0">
            <Ticker symbols={["BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD"]} />
          </div>
          <div className="flex flex-none items-center gap-3">
            <Clock />
            <button className="btn btn-primary" onClick={() => openTicket()}>
              <Icon name="plus" size={16} /> New order
            </button>
          </div>
        </header>
        <main className="page">{children}</main>
      </div>
      {toast ? <div className="toast">{toast}</div> : null}
    </div>
  );
}

export function goTo(path: string) {
  go(path);
}
