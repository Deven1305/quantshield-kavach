// Every key and strategy KAVACH guards: its lane, its level on the safety ladder, how close it is to each limit.
// Also how to connect a real bot, and the sample desk that trades live prices through the gate.
import { useState } from "react";
import { ago, ist, postJSON, rupees } from "../api";
import { CodeAction } from "../components/CodeAction";
import { Icon } from "../components/icons";
import { Card, ModePill, Pill, Rungs } from "../components/ui";
import { useLive, useModes } from "../live";
import { reasonLabel } from "../reasons";
import { CopyText, Usage } from "./bits";

const KINDS: Record<string, string> = {
  perpetual_futures: "perps",
  call_options: "calls",
  put_options: "puts",
  futures: "futures",
};

const MISTAKES = [
  { kind: "fat_finger", label: "Fat-finger size", icon: "alert", note: "10x the lane's largest order" },
  { kind: "price_typo", label: "Price typo", icon: "trendUp", note: "limit 3% through the market" },
  { kind: "wrong_market", label: "Wrong market", icon: "globe", note: "a coin this key never trades" },
  { kind: "leverage_jump", label: "Leverage jump", icon: "zap", note: "50x on a 10x key" },
  { kind: "retry_loop", label: "Retry loop", icon: "reset", note: "45 orders in a burst" },
];

function ConnectBot() {
  const [tab, setTab] = useState<"python" | "curl">("python");
  const python = `import requests

KAVACH = "http://localhost:8080"          # was https://api.india.delta.exchange
HEADERS = {"kavach-key": "<your bot's KAVACH token>"}

order = {"product_symbol": "BTCUSD", "side": "buy", "size": 1,
         "order_type": "limit_order", "limit_price": "46000", "post_only": True}
r = requests.post(f"{KAVACH}/v2/orders", json=order, headers=HEADERS)
print(r.status_code, r.json())   # 200: Delta's own reply · 403: KAVACH_BLOCKED + reasons`;
  const curl = `curl -X POST http://localhost:8080/v2/orders \\
  -H "kavach-key: <your bot's KAVACH token>" -H "content-type: application/json" \\
  -d '{"product_symbol":"BTCUSD","side":"buy","size":1,"order_type":"limit_order","limit_price":"46000","post_only":true}'`;
  return (
    <Card icon="terminal" title="Connect a bot" subtitle="Two changes in your bot's code. KAVACH speaks Delta's own API, so the rest stays the same." bodyClassName="p-4">
      <ol className="mb-3 grid gap-2 text-[0.88rem] md:grid-cols-3">
        <li className="rounded-xl border border-[var(--line)] bg-[rgba(11,18,34,0.6)] p-3">
          <b>1. Base URL</b>
          <p className="muted mt-1 text-[0.8rem]">Send orders to KAVACH instead of api.india.delta.exchange.</p>
        </li>
        <li className="rounded-xl border border-[var(--line)] bg-[rgba(11,18,34,0.6)] p-3">
          <b>2. One header</b>
          <p className="muted mt-1 text-[0.8rem]">
            <span className="code-chip">kavach-key</span> instead of Delta's api-key and signature. Your Delta keys stay on the KAVACH server.
          </p>
        </li>
        <li className="rounded-xl border border-[var(--line)] bg-[rgba(11,18,34,0.6)] p-3">
          <b>3. Read the reply</b>
          <p className="muted mt-1 text-[0.8rem]">Allowed orders return Delta's reply unchanged; refused ones return 403 with reason codes.</p>
        </li>
      </ol>
      <div className="mb-2 flex items-center justify-between">
        <div className="seg">
          <button aria-pressed={tab === "python"} onClick={() => setTab("python")}>
            Python
          </button>
          <button aria-pressed={tab === "curl"} onClick={() => setTab("curl")}>
            curl
          </button>
        </div>
        <CopyText text={tab === "python" ? python : curl} />
      </div>
      <pre className="code">{tab === "python" ? python : curl}</pre>
    </Card>
  );
}

function SampleDesk() {
  const { desk, state, notify, refresh } = useLive();
  const [busy, setBusy] = useState(false);
  const running = Boolean(desk?.running);
  const testnet = state.venue === "delta-testnet";
  const replay = state.venue === "replay";
  const act = async (path: string, body: object = {}) => {
    setBusy(true);
    const r = await postJSON(path, body);
    setBusy(false);
    refresh();
    return r;
  };
  const mistake = async (kind: string, label: string) => {
    const r = await act("/kavach/desk/mistake", { kind });
    const reasons: string[] = r.data?.reasons ?? [];
    if (r.status !== 200) notify(r.data?.error?.message ?? `Could not send: ${r.status}`);
    else if (r.data?.status === 403) notify(`${label}: blocked by KAVACH (${reasons.map(reasonLabel).join(", ")})`);
    else notify(`${label}: the exchange answered ${r.data?.status}`);
  };
  return (
    <Card
      icon="bot"
      title="Sample desk"
      subtitle={`A small bot (key "fleet") quoting BTCUSD and ETHUSD on ${state.venue === "delta-testnet" ? "Delta India testnet" : state.venue === "paper" ? "Delta India's live prices" : "this server's prices"}, through the same gate as any bot.`}
      right={
        running ? (
          desk?.paused ? (
            <Pill tone="warning" icon="hourglass">Paused: key restricted</Pill>
          ) : (
            <Pill tone="good" icon="pulse">Running</Pill>
          )
        ) : (
          <Pill>Stopped</Pill>
        )
      }
    >
      <div className="flex flex-wrap items-center gap-2">
        {running ? (
          <button className="btn" disabled={busy} onClick={() => void act("/kavach/desk/stop")}>
            <Icon name="stop" size={14} /> Stop desk
          </button>
        ) : (
          <button className="btn btn-primary" disabled={busy || replay} onClick={() => void act("/kavach/desk/start", { mistakes: false })}>
            <Icon name="play" size={14} /> Start desk
          </button>
        )}
        {testnet ? <span className="text-xs font-semibold text-[var(--warning)]">Testnet: the desk places real testnet orders (1 to 3 contracts).</span> : null}
        {replay ? <span className="muted text-xs">This server runs the crash replay: the desk needs live prices.</span> : null}
        {running && desk?.paused ? (
          <span className="text-xs font-semibold text-[var(--warning)]">The ladder restricted the fleet key, so the desk waits. Resume the key with your 2FA code below.</span>
        ) : null}
      </div>
      {desk?.started_at ? (
        <div className="mt-3 grid grid-cols-4 gap-2 text-center">
          {[
            ["Sent", desk.sent],
            ["Allowed", desk.allowed],
            ["Blocked", desk.refused],
            ["Exchange errors", desk.venue_errors],
          ].map(([label, value]) => (
            <div key={label} className="rounded-xl border border-[var(--line)] bg-[rgba(11,18,34,0.6)] py-2">
              <div className="text-xl font-extrabold tabular-nums">{value ?? 0}</div>
              <div className="faint text-[0.7rem]">{label}</div>
            </div>
          ))}
        </div>
      ) : null}
      <div className="mt-4">
        <div className="eyebrow mb-2">Make a mistake real bots make</div>
        <div className="grid grid-cols-2 gap-2 xl:grid-cols-5">
          {MISTAKES.map((m) => (
            <button key={m.kind} className="btn flex-col items-start gap-0.5 text-left" disabled={!running || busy} onClick={() => void mistake(m.kind, m.label)}>
              <span className="inline-flex items-center gap-1.5">
                <Icon name={m.icon} size={14} /> {m.label}
              </span>
              <span className="faint text-[0.7rem] font-normal whitespace-normal">{m.note}</span>
            </button>
          ))}
        </div>
        {!running ? <p className="faint mt-2 text-xs">Start the desk to send one. Each goes through the gate; the ladder may then restrict the key until you resume it with 2FA.</p> : null}
      </div>
      {desk?.recent_mistakes?.length ? (
        <div className="mt-3 flex flex-col gap-1.5">
          {desk.recent_mistakes.slice(0, 5).map((m: any, i: number) => (
            <div key={`${m.ts}-${i}`} className="flex items-center justify-between gap-2 rounded-lg bg-[rgba(11,18,34,0.6)] px-3 py-1.5 text-[0.8rem]">
              <span className="font-semibold">{m.label}</span>
              <span className="flex items-center gap-2">
                {m.status === 403 ? <Pill tone="critical" icon="ban">{(m.reasons ?? []).map(reasonLabel).join(", ") || "blocked"}</Pill> : <Pill tone="warning">HTTP {m.status ?? "–"}</Pill>}
                <span className="faint mono text-[0.7rem]">{ist(m.ts, true)}</span>
              </span>
            </div>
          ))}
        </div>
      ) : null}
    </Card>
  );
}

function KeyCard({ k }: { k: any }) {
  const { state, notify, refresh, status } = useLive();
  const modes = useModes();
  const mode = modes[k.id] ?? "NORMAL";
  const s = state.keyState[k.id] ?? {};
  const lane = k.lane ?? {};
  const kinds = (lane.allowed_kinds ?? []).map((x: string) => KINDS[x] ?? x).join(", ");
  const freeze = async () => {
    const r = await postJSON(`/kavach/keys/${k.id}/mode`, { mode: "FROZEN_2FA", cause: "owner froze the key" });
    notify(r.status === 200 ? `${k.label} frozen: its risky orders are cancelled` : `Could not freeze: ${r.data?.error?.message ?? r.status}`);
    refresh();
  };
  const positions = Object.entries(k.positions ?? {}).filter(([, size]) => size);
  return (
    <div className="card flex flex-col gap-3 p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="grid h-9 w-9 place-items-center rounded-xl bg-[var(--surface-3)] text-[var(--brand)]">
              <Icon name={k.kind === "Strategy" ? "users" : k.id.startsWith("agent") ? "news" : "bot"} size={18} />
            </span>
            <div className="min-w-0">
              <div className="truncate font-bold">{k.label}</div>
              <div className="faint mono text-[0.72rem]">
                {k.id} · {k.kind === "Strategy" ? "Marketplace strategy" : "API key"} · lane v{k.lane_version}
              </div>
            </div>
          </div>
        </div>
        <div className="flex flex-col items-end gap-1.5">
          <ModePill mode={mode} />
          <Rungs mode={mode} />
        </div>
      </div>
      <div className="flex flex-wrap gap-1.5 text-[0.74rem]">
        <span className="code-chip">{(lane.allowed_underlyings ?? []).join(" · ")} {kinds}</span>
        {lane.perp_hedge_only ? <span className="code-chip">perps only to hedge</span> : null}
        <span className="code-chip">≤ {lane.max_size} contracts</span>
        <span className="code-chip">≤ {(lane.max_leverage_x100 ?? 0) / 100}x</span>
        {status?.collar_bps ? <span className="code-chip">collar {status.collar_bps / 100}%</span> : null}
        {k.l4_enabled ? <span className="code-chip">L4 flatten opted in</span> : null}
      </div>
      <div className="grid gap-2.5">
        <Usage label="Orders this minute" used={s.pace_1m ?? 0} limit={lane.max_pace_1m ?? 0} format={(v) => String(Math.round(v))} />
        <Usage label="Net delta" used={Math.abs(s.net_delta_milli ?? 0)} limit={lane.max_net_delta_milli ?? 0} format={(v) => `${(v / 1000).toFixed(3)} BTC`} />
        <Usage label="Day loss" used={Math.max(0, -(s.day_pnl_inr ?? 0))} limit={lane.day_loss_cap_inr ?? 0} format={(v) => rupees(v)} />
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--line)] pt-3">
        <div className="faint text-[0.76rem]">
          {positions.length ? positions.map(([sym, size]) => `${sym} ${size}`).join(" · ") : "no positions"} · {s.open_orders ?? 0} open orders
          {state.modes[k.id]?.since ? ` · level since ${ago(state.modes[k.id].since)}` : ""}
        </div>
        <div className="flex items-center gap-2">
          {mode !== "NORMAL" ? (
            <CodeAction
              label="Resume"
              onSubmit={async (code) => {
                const r = await postJSON(`/kavach/keys/${k.id}/resume`, { code });
                refresh();
                return r.status === 200 ? "resumed: back to normal" : `refused: ${r.data?.error?.message ?? r.data?.error?.code ?? r.status}`;
              }}
            />
          ) : null}
          {mode !== "FROZEN_2FA" ? (
            <button className="btn btn-sm btn-danger" onClick={() => void freeze()}>
              <Icon name="lock" size={13} /> Freeze
            </button>
          ) : null}
        </div>
      </div>
      {state.modes[k.id]?.cause && mode !== "NORMAL" ? <div className="muted -mt-1 text-[0.76rem]">Why: {state.modes[k.id].cause}</div> : null}
    </div>
  );
}

export function Bots() {
  const { keys, status } = useLive();
  return (
    <>
      <div className="grid grid-cols-12 gap-4">
        <div className="col-span-12 2xl:col-span-6">
          <SampleDesk />
        </div>
        <div className="col-span-12 2xl:col-span-6">
          <ConnectBot />
        </div>
      </div>
      {!status?.owner_2fa ? (
        <div className="result" data-tone="warning">
          <b>2FA is not set up.</b> <span className="muted">Resuming a key, approving a close-all and approving a lane need the owner's TOTP code. Set TOTP_SECRET in .env and add it to an authenticator app.</span>
        </div>
      ) : null}
      <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-4">
        {keys.map((k) => (
          <KeyCard key={k.id} k={k} />
        ))}
      </div>
    </>
  );
}
