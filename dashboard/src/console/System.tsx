// The plumbing, for the owner and for judges: where orders go, where prices come from, how fast the gate is.
import { ago, inr, ist, ms } from "../api";
import { Card, Pill } from "../components/ui";
import { useLive, VENUES } from "../live";

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4 border-b border-[var(--line)] py-2 text-[0.88rem] last:border-0">
      <span className="faint">{label}</span>
      <span className="text-right font-semibold">{children}</span>
    </div>
  );
}

/** The gate's own data, which the display prices above can hide: on testnet it comes from KAVACH's own feed. */
function GateData({ gate }: { gate: any }) {
  if (!gate) return <>–</>;
  if (gate.stale) return <Pill tone="critical">stale: new risk refused</Pill>;
  return <Pill tone="good">fresh</Pill>;
}

function GateFeed({ feed }: { feed: any }) {
  if (feed.following) return <span>following since {ist(feed.since, true)} IST</span>;
  const wait = feed.retry_at ? Math.max(0, Math.round(feed.retry_at - Date.now() / 1000)) : null;
  return (
    <span>
      <Pill tone="warning">restarting</Pill>
      <span className="faint mt-1 block text-xs font-normal">
        {feed.error ?? "stopped"}
        {wait !== null ? ` · next try in ${wait} s` : ""}
      </span>
    </span>
  );
}

export function System() {
  const { state, status, ladder, keys } = useLive();
  const metrics = state.metrics ?? {};
  const venue = VENUES[state.venue ?? ""];
  const hb = ladder.heartbeat;
  const budget = metrics.rate_limit;
  const age = state.market?.age_seconds;
  return (
    <div className="grid gap-4 lg:grid-cols-2 2xl:grid-cols-3">
      <Card icon="globe" title="Where orders go" subtitle="The venue this server forwards allowed orders to.">
        <Row label="Venue">
          <Pill tone={venue?.tone ?? "neutral"}>{venue?.label ?? state.venue ?? "–"}</Pill>
        </Row>
        <Row label="What that means">{venue?.detail ?? "–"}</Row>
        <Row label="Signing">{state.venue === "delta-testnet" ? "Delta India testnet only (production refused by the signer)" : "nothing is signed"}</Row>
        <Row label="Server started">{state.serverStartedAt ? `${ist(state.serverStartedAt, true)} IST` : "–"}</Row>
        <Row label="Event stream">{state.connected ? <Pill tone="good" icon="pulse">connected</Pill> : <Pill tone="warning">reconnecting</Pill>}</Row>
      </Card>
      <Card icon="candles" title="Prices" subtitle="What the gate uses to price risk.">
        <Row label="Source">{state.market?.source ?? "fixed prices (dry run)"}</Row>
        <Row label="Age">{age !== null && age !== undefined ? <Pill tone={age < 6 ? "good" : "warning"}>{age} s</Pill> : "–"}</Row>
        <Row label="Failed polls">{state.market?.errors ?? 0}</Row>
        <Row label="Stale keys">{state.staleKeys ?? "–"}</Row>
        <Row label="Gate's own data">
          <GateData gate={status?.gate} />
        </Row>
        {status?.gate?.feed ? (
          <Row label="Gate's own feed">
            <GateFeed feed={status.gate.feed} />
          </Row>
        ) : null}
        <Row label="If prices stop">new risk is refused after a few seconds; exits still pass</Row>
      </Card>
      <Card icon="timer" title="Gate latency" subtitle="Measured on every decision, in this process.">
        <Row label="Cedar policy p50 / p99">
          {ms(metrics.cedar_us?.p50)} / {ms(metrics.cedar_us?.p99)} ms
        </Row>
        <Row label="All of KAVACH p50 / p99">
          {ms(metrics.kavach_overhead_us?.p50)} / {ms(metrics.kavach_overhead_us?.p99)} ms
        </Row>
        <Row label="Exchange round trip p50">{metrics.upstream_ms?.p50 !== null && metrics.upstream_ms?.p50 !== undefined ? `${Number(metrics.upstream_ms.p50).toFixed(1)} ms` : "–"}</Row>
        <Row label="Decisions measured">{inr(metrics.cedar_us?.n ?? 0)}</Row>
        <Row label="Fail-safe refusals">{metrics.outcomes?.fail_safe ?? 0}</Row>
      </Card>
      <Card icon="pulse" title="Dead man's switch" subtitle="Delta's heartbeat: if KAVACH stops, Delta cancels the open orders.">
        {hb ? (
          <>
            <Row label="Status">{hb.alive ? <Pill tone="good">alive</Pill> : <Pill tone="critical">lapsed</Pill>}</Row>
            <Row label="Last acknowledgement">{hb.last_ack ? ago(hb.last_ack) : "–"}</Row>
            <Row label="TTL">{hb.ttl_ms ? `${hb.ttl_ms / 1000} s` : "–"}</Row>
            <Row label="Watcher healthy">{hb.watcher_healthy ? "yes" : "no: the heartbeat lapses on purpose"}</Row>
          </>
        ) : (
          <p className="muted text-sm">Runs on Delta testnet. Paper and dry run have no exchange to cancel orders.</p>
        )}
      </Card>
      <Card icon="gauge" title="Delta rate limit" subtitle="Weight left in this 5-minute window, as KAVACH counts it.">
        {budget ? (
          <>
            <Row label="Remaining">
              {inr(budget.remaining)} of {inr(budget.budget)}
            </Row>
            <div className="bar mt-2">
              <span style={{ width: `${Math.max(2, (budget.remaining / budget.budget) * 100)}%` }} />
            </div>
          </>
        ) : (
          <p className="muted text-sm">Counted on testnet, where KAVACH signs calls with your key.</p>
        )}
      </Card>
      <Card icon="shield" title="Protection" subtitle="What is guarded right now.">
        <Row label="Keys and strategies">{keys.length}</Row>
        <Row label="Products priced">{status?.products ?? "–"}</Row>
        <Row label="Price collar">{status?.collar_bps ? `${status.collar_bps / 100}%` : "off"}</Row>
        <Row label="Owner 2FA">{status?.owner_2fa ? <Pill tone="good">set up</Pill> : <Pill tone="warning">not set</Pill>}</Row>
        <Row label="Alerts">this console</Row>
      </Card>
    </div>
  );
}
