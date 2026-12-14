// The public page: what KAVACH is, how it works, the controls, and a live panel fed by the running server.
import { ist, ms, pct, price } from "../api";
import { Logo } from "../console/Shell";
import { Outcome, ReasonChips } from "../console/bits";
import { Icon } from "../components/icons";
import { useLive, VENUES } from "../live";
import { CONTROLS } from "../reasons";

function LivePanel() {
  const { state, keys } = useLive();
  const btc = state.market?.quotes?.find((q) => q.symbol === "BTCUSD");
  const m = state.metrics ?? {};
  const o = m.outcomes ?? {};
  const checked = (o.allowed ?? 0) + (o.denied ?? 0) + (o.held ?? 0);
  const feed = state.decisions.filter((d) => !d._replay).slice(0, 5);
  const venue = VENUES[state.venue ?? ""];
  return (
    <div className="card overflow-hidden">
      <div className="flex items-center justify-between border-b border-[var(--line)] px-4 py-3">
        <span className="inline-flex items-center gap-2 text-sm font-bold">
          <span className={`dot ${state.connected ? "live" : ""}`} style={{ background: state.connected ? "var(--good)" : "var(--warning)" }} />
          {state.connected ? "Live from this KAVACH server" : "Connecting to the server…"}
        </span>
        <span className="faint text-xs">{venue?.label ?? ""}</span>
      </div>
      <div className="grid grid-cols-2 gap-px bg-[var(--line)]">
        {[
          ["BTC mark (Delta India)", btc ? price(btc.mark) : "–", btc ? pct(btc.change_24h_pct) : "", btc && (btc.change_24h_pct ?? 0) >= 0],
          ["Orders checked", checked.toLocaleString("en-IN"), `${(o.denied ?? 0).toLocaleString("en-IN")} blocked`, null],
          ["Gate latency p99", `${ms(m.kavach_overhead_us?.p99)} ms`, `Cedar ${ms(m.cedar_us?.p99)} ms`, null],
          ["Keys protected", String(keys.length), "bots, agents, strategies", null],
        ].map(([label, value, foot, up]) => (
          <div key={String(label)} className="bg-[#0f1629] px-4 py-3">
            <div className="eyebrow">{label}</div>
            <div className="mt-1 text-2xl font-extrabold tabular-nums">{value}</div>
            <div className={`text-xs font-semibold ${up === null ? "faint" : up ? "up" : "down"}`}>{foot}</div>
          </div>
        ))}
      </div>
      <div className="px-4 py-3">
        <div className="eyebrow mb-2">Latest decisions</div>
        {feed.length === 0 ? (
          <p className="faint text-sm">Orders appear here as bots trade through KAVACH.</p>
        ) : (
          <div className="flex flex-col gap-1.5">
            {feed.map((d) => (
              <div key={d._seq} className="appear flex items-center justify-between gap-2 text-[0.82rem]">
                <span className="mono faint">{ist(d.ts, true)}</span>
                <span className="truncate font-semibold">
                  {d.side} {d.size} {d.symbol}
                </span>
                {d.decision === "deny" ? <ReasonChips reasons={d.reasons} max={1} /> : <Outcome d={d} />}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

const STEPS = [
  { icon: "bot", title: "Your bot sends the order to KAVACH", text: "Same Delta API and the same JSON. The bot changes its base URL and adds one header; your Delta keys stay on the KAVACH server." },
  { icon: "shieldCheck", title: "KAVACH checks it inline", text: "A deterministic Cedar policy compares the order with the key's lane: size, price collar, pace, leverage, markets, net delta, day loss. About a millisecond." },
  { icon: "arrowRight", title: "Delta gets only what is in line", text: "Allowed orders go through unchanged. Refused ones come back as 403 with plain reason codes. A drift watcher and a safety ladder react when behaviour turns." },
];

const STORIES = [
  { icon: "trendDown", title: "The 10 Oct 2025 crash", text: "A short-volatility bot with a retry bug kept selling into a falling market. Replayed minute by minute on the real BTC mark." },
  { icon: "news", title: "A poisoned AI agent", text: "A trading agent reads fake news and tries to go all in through its tools. Every tool call meets the same gate." },
  { icon: "users", title: "A strategy breaks its mandate", text: "An Algo Marketplace strategy suddenly trades a coin and a leverage its subscribers never signed up for." },
];

export function Landing() {
  const snippet = `# your bot, before: requests.post("https://api.india.delta.exchange/v2/orders", ...)
r = requests.post("http://localhost:8080/v2/orders",
                  headers={"kavach-key": TOKEN}, json=order)
# 200 -> Delta's reply, unchanged    403 -> {"code": "KAVACH_BLOCKED", "reasons": ["SIZE_ABOVE_LANE"]}`;
  return (
    <div className="viz-root landing">
      <nav className="landing-nav">
        <a href="#/" className="flex items-center gap-2.5 no-underline">
          <Logo size={32} />
          <span className="text-[1.1rem] font-extrabold tracking-wide text-white">KAVACH</span>
        </a>
        <a className="link hidden md:inline" href="#how">
          How it works
        </a>
        <a className="link hidden md:inline" href="#controls">
          Controls
        </a>
        <a className="link hidden md:inline" href="#developers">
          Developers
        </a>
        <a href="#/app/overview" className="btn btn-primary ml-auto no-underline">
          Open console <Icon name="arrowRight" size={15} />
        </a>
      </nav>

      <header className="section grid items-center gap-10 pt-16 lg:grid-cols-[1.15fr_1fr]">
        <div>
          <span className="pill" data-tone="brand">
            <Icon name="shieldCheck" size={13} /> Pre-trade safety for automated trading on Delta Exchange India
          </span>
          <h1 className="hero-title mt-5">
            Stop a runaway bot <span className="gradient-text">before the exchange sees its order.</span>
          </h1>
          <p className="muted mt-5 max-w-[640px] text-[1.08rem] leading-relaxed">
            KAVACH sits between your trading bots and Delta. It checks every order against limits learned from how that bot normally trades, refuses what is out of line with a reason, and freezes a key or flattens a position when the market turns.
          </p>
          <div className="mt-7 flex flex-wrap gap-3">
            <a href="#/app/check" className="btn btn-primary px-5 py-3 text-base no-underline">
              <Icon name="shieldCheck" size={16} /> Check an order, live
            </a>
            <a href="#/app/overview" className="btn px-5 py-3 text-base no-underline">
              Open the console <Icon name="arrowRight" size={16} />
            </a>
          </div>
          <div className="faint mt-6 flex flex-wrap gap-x-5 gap-y-2 text-[0.84rem]">
            {["Deterministic Cedar policies", "No AI in the order path", "Fails safe, never open", "Delta-compatible API"].map((t) => (
              <span key={t} className="inline-flex items-center gap-1.5">
                <Icon name="check" size={14} className="text-[var(--good)]" /> {t}
              </span>
            ))}
          </div>
        </div>
        <LivePanel />
      </header>

      <section id="how" className="section border-t border-[var(--line)]">
        <div className="eyebrow">How it works</div>
        <h2 className="section-title mt-2">One hop between your bot and the exchange</h2>
        <div className="mt-8 grid items-stretch gap-4 lg:grid-cols-3">
          {STEPS.map((s, i) => (
            <div key={s.title} className="feature">
              <div className="flex items-center gap-3">
                <span className="grid h-10 w-10 place-items-center rounded-xl bg-[var(--surface-3)] text-[var(--brand)]">
                  <Icon name={s.icon} size={19} />
                </span>
                <span className="faint text-sm font-bold">Step {i + 1}</span>
              </div>
              <h3 className="mt-3 text-lg font-bold">{s.title}</h3>
              <p className="muted mt-2 text-[0.92rem] leading-relaxed">{s.text}</p>
            </div>
          ))}
        </div>
        <div className="mt-8 grid items-center gap-3 md:grid-cols-[1fr_auto_1.4fr_auto_1fr]">
          <div className="flow-node">
            <Icon name="bot" size={22} className="mx-auto text-[var(--brand)]" />
            <div className="mt-1 font-bold">Bots, agents, strategies</div>
            <div className="faint text-xs">any client of Delta's API</div>
          </div>
          <Icon name="arrowRight" size={22} className="faint mx-auto hidden md:block" />
          <div className="flow-node" style={{ borderColor: "var(--brand)", boxShadow: "0 0 40px rgba(78,161,255,0.15)" }}>
            <Icon name="shieldCheck" size={24} className="mx-auto text-[var(--brand)]" />
            <div className="mt-1 font-extrabold">KAVACH</div>
            <div className="faint text-xs">Cedar gate · live risk state · drift watch · safety ladder · alerts</div>
          </div>
          <Icon name="arrowRight" size={22} className="faint mx-auto hidden md:block" />
          <div className="flow-node">
            <Icon name="globe" size={22} className="mx-auto text-[var(--brand)]" />
            <div className="mt-1 font-bold">Delta Exchange India</div>
            <div className="faint text-xs">testnet, with a dead man's switch</div>
          </div>
        </div>
      </section>

      <section id="controls" className="section border-t border-[var(--line)]">
        <div className="eyebrow">Controls</div>
        <h2 className="section-title mt-2">The checks risk teams and regulators ask for, on every order</h2>
        <p className="muted mt-3 max-w-[760px]">The same pre-trade controls the FIA, MiFID II (RTS 6) and the SEC market access rule describe, with limits learned per key instead of one setting for everyone.</p>
        <div className="mt-8 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {CONTROLS.map((c) => (
            <div key={c.name} className="feature">
              <div className="font-bold">{c.name}</div>
              <p className="muted mt-1.5 text-[0.86rem] leading-relaxed">{c.what}</p>
              <div className="faint mt-3 text-[0.72rem]">{c.standard}</div>
            </div>
          ))}
        </div>
      </section>

      <section className="section border-t border-[var(--line)]">
        <div className="eyebrow">Proven on real incidents</div>
        <h2 className="section-title mt-2">Built for the ways bots actually fail</h2>
        <div className="mt-8 grid gap-4 lg:grid-cols-3">
          {STORIES.map((s) => (
            <a key={s.title} href="#/app/simulations" className="feature no-underline transition hover:border-[var(--line-strong)]">
              <Icon name={s.icon} size={22} className="text-[var(--brand)]" />
              <h3 className="mt-3 text-lg font-bold text-white">{s.title}</h3>
              <p className="muted mt-2 text-[0.92rem] leading-relaxed">{s.text}</p>
              <span className="mt-3 inline-flex items-center gap-1 text-sm font-semibold text-[var(--brand)]">
                Replay it <Icon name="arrowRight" size={14} />
              </span>
            </a>
          ))}
        </div>
      </section>

      <section id="developers" className="section grid gap-8 border-t border-[var(--line)] lg:grid-cols-2">
        <div>
          <div className="eyebrow">Developers</div>
          <h2 className="section-title mt-2">Two lines change in your bot</h2>
          <ul className="muted mt-5 flex flex-col gap-3 text-[0.95rem]">
            {[
              "Delta-compatible routes: /v2/orders, /v2/orders/batch, /v2/orders/all, leverage, close_all, and the reads",
              "Refusals are HTTP 403 KAVACH_BLOCKED with machine-readable reason codes",
              "A live event stream for dashboards; every number comes from the event log",
              "Runs on paper (live Delta India prices) or on Delta testnet; it never signs for production",
            ].map((t) => (
              <li key={t} className="flex gap-2">
                <Icon name="check" size={17} className="mt-0.5 flex-none text-[var(--good)]" /> {t}
              </li>
            ))}
          </ul>
        </div>
        <pre className="code self-center">{snippet}</pre>
      </section>

      <footer className="faint flex flex-wrap items-center justify-between gap-3 border-t border-[var(--line)] px-[6vw] py-8 text-sm">
        <span className="inline-flex items-center gap-2">
          <Logo size={22} /> KAVACH by Team QuantShield · Delta × Techfest 2026, IIT Bombay
        </span>
        <span>Paper and testnet only: KAVACH never signs for a production exchange.</span>
      </footer>
    </div>
  );
}
