// The account behind the keys: equity over the session, positions marked to the live price, open orders, fills.
import { Area, AreaChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ist, postJSON, price, rupees, usd } from "../api";
import { axisTick, C, tooltipStyle } from "../components/colours";
import { Icon } from "../components/icons";
import { Card, Empty, Pill } from "../components/ui";
import { useLive, VENUES } from "../live";
import { Kpi, SideText } from "./bits";

function Money({ value, rate, sign = false }: { value: number | null | undefined; rate: number; sign?: boolean }) {
  if (value === null || value === undefined) return <span className="faint">–</span>;
  return (
    <span>
      {usd(value, { sign })} <span className="faint text-[0.78rem]">{rupees(value * rate, sign)}</span>
    </span>
  );
}

/** The trader's real Delta India account, read with a read-only key: KAVACH never trades on it. */
function RealAccount() {
  const { liveAccount } = useLive();
  // an optional add-on: nothing shows until a read-only key is set up (then its data, or why it could not be read)
  if (!liveAccount || (!liveAccount.available && !liveAccount.error)) return null;
  if (!liveAccount.available) {
    return (
      <div className="result flex flex-wrap items-center gap-2 text-[0.84rem]">
        <Icon name="key" size={16} className="text-[var(--brand)]" />
        <b>Your real Delta India account</b>
        <span className="muted">
          {liveAccount.error
            ? `could not be read (${liveAccount.error_code ?? liveAccount.error}): run uv run python -m kavach.tools.check_keys to see why.`
            : "is not connected (optional). A read-only key from your real Delta India account shows its balances and positions here: see docs/OPTIONAL_SETUP.md."}
        </span>
      </div>
    );
  }
  const positions: any[] = liveAccount.positions ?? [];
  const fills: any[] = liveAccount.fills ?? [];
  const orders: any[] = liveAccount.open_orders ?? [];
  return (
    <Card icon="wallet" title="Your Delta India account" subtitle="Read with a read-only key, refreshed every 10 s. KAVACH never places an order here." right={<Pill tone="good" icon="lock">read-only</Pill>} bodyClassName="p-4">
      <div className="grid gap-4 lg:grid-cols-3">
        <div>
          <div className="eyebrow mb-1.5">Wallets</div>
          {(liveAccount.wallets ?? []).length ? (
            <table className="table">
              <tbody>
                {liveAccount.wallets.map((w: any) => (
                  <tr key={w.asset}>
                    <td className="font-semibold">{w.asset}</td>
                    <td className="text-right tabular-nums">{w.balance}</td>
                    <td className="faint text-right tabular-nums">{w.available ?? "–"} free</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="faint text-sm">No balance on this account.</p>
          )}
        </div>
        <div>
          <div className="eyebrow mb-1.5">Positions ({positions.length})</div>
          {positions.length ? (
            <table className="table">
              <tbody>
                {positions.map((p: any) => (
                  <tr key={p.symbol}>
                    <td className="font-semibold">{p.symbol}</td>
                    <td className={`text-right tabular-nums ${p.size > 0 ? "up" : "down"}`}>{p.size}</td>
                    <td className="faint text-right tabular-nums">{price(p.entry)}</td>
                    <td className={`text-right tabular-nums ${(p.upl_usd ?? 0) >= 0 ? "up" : "down"}`}>{p.upl_usd === null ? "–" : usd(p.upl_usd, { sign: true })}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="faint text-sm">No open positions.</p>
          )}
          <p className="faint mt-1 text-xs">{orders.length} open orders</p>
        </div>
        <div>
          <div className="eyebrow mb-1.5">Latest fills</div>
          {fills.length ? (
            <table className="table">
              <tbody>
                {fills.slice(0, 6).map((f: any, i: number) => (
                  <tr key={`${f.order_id}-${i}`}>
                    <td className="font-semibold">{f.symbol}</td>
                    <td>
                      <SideText side={f.side} size={f.size} />
                    </td>
                    <td className="text-right tabular-nums">{price(f.price)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="faint text-sm">No recent fills.</p>
          )}
        </div>
      </div>
    </Card>
  );
}

export function Portfolio() {
  const { account, equity, state, keys, openTicket, notify, refresh } = useLive();
  if (!account?.available) {
    const venue = VENUES[state.venue ?? ""];
    return (
      <>
      <RealAccount />
      <Card icon="wallet" title="No exchange account on this server" subtitle={venue ? `${venue.label}: ${venue.detail}` : undefined}>
        <Empty icon="wallet" title="Run on live prices or on testnet to see an account">
          {account?.error
            ? `Delta testnet did not answer the account read (${account.error}). Check the key and the whitelisted IP.`
            : "Start the server with KAVACH_VENUE=paper for a paper account on Delta India's live prices, or with testnet keys for the real testnet account."}
        </Empty>
      </Card>
      </>
    );
  }
  const rate = account.inr_per_usd ?? 85;
  const paper = account.venue === "paper";
  const unrealized = account.unrealized_usd ?? 0;
  const positions: any[] = account.positions ?? [];
  const orders: any[] = account.open_orders ?? [];
  const fills: any[] = account.fills ?? [];
  const owners = (symbol: string) => keys.filter((k) => k.positions?.[symbol]).map((k) => k.id);

  const cancel = async (o: any) => {
    if (!o.principal) {
      notify("This order was not placed through KAVACH; cancel it on Delta.");
      return;
    }
    const r = await postJSON("/kavach/console/cancel", { principal: o.principal, id: o.id, product_id: o.product_id });
    notify(r.data?.status === 200 ? `Order ${o.id} cancelled` : `Cancel refused: ${r.data?.response?.error?.code ?? r.status}`);
    refresh();
  };

  return (
    <>
      <RealAccount />
      <div className="eyebrow -mb-2">{paper ? "KAVACH's paper account on live prices" : "The testnet account KAVACH trades on"}</div>
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">
        <Kpi icon="wallet" label={paper ? "Paper equity" : "Wallet balance"} value={usd(account.equity_usd ?? account.balance_usd)} foot={rupees((account.equity_usd ?? account.balance_usd ?? 0) * rate)} />
        <Kpi
          icon={unrealized >= 0 ? "trendUp" : "trendDown"}
          label="Unrealized P&L"
          value={<span className={unrealized >= 0 ? "up" : "down"}>{usd(unrealized, { sign: true })}</span>}
          foot={rupees(unrealized * rate, true)}
          tone={unrealized >= 0 ? "good" : "critical"}
        />
        <Kpi icon="checkCircle" label="Realized P&L" value={account.realized_usd !== undefined ? usd(account.realized_usd, { sign: true }) : "–"} foot={account.fees_usd !== undefined ? `fees ${usd(account.fees_usd)}` : "from Delta"} tone="neutral" />
        <Kpi icon="lock" label="Margin in use" value={account.margin_used_usd !== undefined ? usd(account.margin_used_usd) : "–"} foot={paper ? "maintenance margin" : "see Delta"} tone="warning" />
        <Kpi icon="bolt" label="Available" value={usd(account.available_usd)} foot={paper ? `started with ${usd(account.capital_usd)}` : "available balance"} tone="good" />
      </div>

      <Card
        icon="trendUp"
        title={paper ? "Equity this session" : "Balance this session"}
        subtitle={`Sampled every 2 s from the ${paper ? "paper account (marked to Delta India's live prices)" : "testnet account"}.`}
        bodyClassName="px-2 pt-3 pb-1"
      >
        {equity.length < 2 ? (
          <div className="muted px-3 pb-4 text-sm">The curve starts after two samples.</div>
        ) : (
          <div className="h-[220px]">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={equity} margin={{ top: 8, right: 16, bottom: 4, left: 8 }}>
                <defs>
                  <linearGradient id="eq" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={C.series1} stopOpacity={0.35} />
                    <stop offset="100%" stopColor={C.series1} stopOpacity={0} />
                  </linearGradient>
                </defs>
                <XAxis dataKey="ts" tickFormatter={(t) => ist(t)} tick={axisTick} stroke={C.grid} minTickGap={60} />
                <YAxis domain={["auto", "auto"]} tickFormatter={(v) => usd(v)} tick={axisTick} stroke={C.grid} width={84} />
                <Tooltip {...tooltipStyle} labelFormatter={(t) => `${ist(Number(t), true)} IST`} formatter={(v) => [usd(Number(v)), "Equity"]} />
                <Area type="monotone" dataKey="value" stroke={C.series1} strokeWidth={2} fill="url(#eq)" isAnimationActive={false} />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        )}
      </Card>

      <div className="grid grid-cols-12 gap-4">
        <Card className="col-span-12 2xl:col-span-7" icon="layers" title="Positions" subtitle="Marked to the live mark price." right={<Pill tone="brand">{positions.length}</Pill>} bodyClassName="">
          {positions.length === 0 ? (
            <Empty icon="layers" title="No open positions">Positions appear when an order fills.</Empty>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Side</th>
                  <th className="text-right">Size</th>
                  <th className="text-right">Entry</th>
                  <th className="text-right">Mark</th>
                  <th className="text-right">Unrealized</th>
                  <th>Keys</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {positions.map((p) => {
                  const keyIds = owners(p.symbol);
                  return (
                    <tr key={p.symbol}>
                      <td className="font-bold">{p.symbol}</td>
                      <td>
                        <Pill tone={p.size > 0 ? "good" : "critical"}>{p.size > 0 ? "Long" : "Short"}</Pill>
                      </td>
                      <td className="text-right tabular-nums">{Math.abs(p.size)}</td>
                      <td className="text-right tabular-nums">{price(p.entry)}</td>
                      <td className="text-right tabular-nums">{price(p.mark)}</td>
                      <td className={`text-right font-semibold tabular-nums ${(p.upl_usd ?? 0) >= 0 ? "up" : "down"}`}>
                        <Money value={p.upl_usd} rate={rate} sign />
                      </td>
                      <td className="faint text-xs">{keyIds.join(", ") || "–"}</td>
                      <td className="text-right">
                        <button
                          className="btn btn-sm"
                          onClick={() =>
                            openTicket({
                              principal: keyIds[0],
                              symbol: p.symbol,
                              side: p.size > 0 ? "sell" : "buy",
                              size: Math.abs(p.size),
                              orderType: "market_order",
                              reduceOnly: true,
                            })
                          }
                        >
                          Close
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </Card>

        <Card className="col-span-12 2xl:col-span-5" icon="clock" title="Open orders" subtitle="Resting on the book." right={<Pill tone="brand">{orders.length}</Pill>} bodyClassName="">
          {orders.length === 0 ? (
            <Empty icon="clock" title="No open orders" />
          ) : (
            <div className="max-h-[340px] overflow-y-auto">
              <table className="table">
                <thead>
                  <tr>
                    <th>Order</th>
                    <th>Key</th>
                    <th>Side</th>
                    <th className="text-right">Price</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {orders.map((o) => (
                    <tr key={o.id}>
                      <td>
                        <div className="font-semibold">{o.product_symbol}</div>
                        <div className="faint mono text-[0.7rem]">#{o.id}</div>
                      </td>
                      <td className="text-xs">{o.principal ?? <span className="faint">outside KAVACH</span>}</td>
                      <td>
                        <SideText side={o.side} size={o.unfilled_size ?? o.size} />
                      </td>
                      <td className="text-right tabular-nums">{price(Number(o.limit_price))}</td>
                      <td className="text-right">
                        <button className="btn btn-sm" onClick={() => void cancel(o)}>
                          <Icon name="x" size={13} /> Cancel
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        {paper ? (
          <Card className="col-span-12" icon="check" title="Fills" subtitle="Executions on the paper account, newest first, at Delta India's live bid and ask." right={<Pill tone="brand">{fills.length}</Pill>} bodyClassName="">
            {fills.length === 0 ? (
              <Empty icon="check" title="No fills yet" />
            ) : (
              <div className="max-h-[360px] overflow-y-auto">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Time (IST)</th>
                      <th>Symbol</th>
                      <th>Side</th>
                      <th className="text-right">Price</th>
                      <th className="text-right">Fee</th>
                      <th>Order</th>
                    </tr>
                  </thead>
                  <tbody>
                    {fills.slice(0, 120).map((f, i) => (
                      <tr key={`${f.order_id}-${i}`}>
                        <td className="mono faint">{ist(f.ts, true)}</td>
                        <td className="font-semibold">{f.symbol}</td>
                        <td>
                          <SideText side={f.side} size={f.size} />
                          {f.liquidation ? <Pill tone="critical">liquidation</Pill> : null}
                        </td>
                        <td className="text-right tabular-nums">{price(f.price)}</td>
                        <td className="text-right tabular-nums">{usd(f.fee_usd)}</td>
                        <td className="mono faint text-xs">#{f.order_id}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        ) : (
          <Card className="col-span-12" icon="wallet" title="Wallets" subtitle="Delta testnet balances." bodyClassName="">
            <table className="table">
              <thead>
                <tr>
                  <th>Asset</th>
                  <th className="text-right">Balance</th>
                  <th className="text-right">Available</th>
                </tr>
              </thead>
              <tbody>
                {(account.wallets ?? []).map((w: any) => (
                  <tr key={w.asset}>
                    <td className="font-semibold">{w.asset}</td>
                    <td className="text-right tabular-nums">{w.balance}</td>
                    <td className="text-right tabular-nums">{w.available ?? "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        )}
      </div>
    </>
  );
}
