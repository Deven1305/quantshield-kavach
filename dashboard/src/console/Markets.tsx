// The live watchlist: Delta India's public tickers as KAVACH follows them (the gate prices every order with these).
import { pct, price, usd } from "../api";
import { Icon } from "../components/icons";
import { Card, Empty, Pill } from "../components/ui";
import { useLive } from "../live";
import { Sparkline } from "./bits";

export function Markets() {
  const { state, openTicket } = useLive();
  const market = state.market;
  const quotes = market?.quotes ?? [];
  const age = market?.age_seconds;
  return (
    <Card
      icon="candles"
      title="Perpetual futures"
      subtitle={market?.source ? `${market.source}. Updated every 2 s; the gate re-prices on every poll.` : "No live market on this server."}
      right={market?.source ? <Pill tone={age !== null && age !== undefined && age < 6 ? "good" : "warning"} icon="pulse">{age ?? "–"} s old</Pill> : null}
      bodyClassName=""
    >
      {quotes.length === 0 ? (
        <Empty icon="candles" title="Prices offline">
          The dry-run server uses fixed prices. Start it with KAVACH_VENUE=paper to follow Delta India's live prices, or on testnet.
        </Empty>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>Market</th>
              <th className="text-right">Mark</th>
              <th className="text-right">24h</th>
              <th>Last 3 min</th>
              <th className="text-right">Bid</th>
              <th className="text-right">Ask</th>
              <th className="text-right">24h range</th>
              <th className="text-right">24h volume</th>
              <th className="text-right">Open interest</th>
              <th className="text-right">Funding</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {quotes.map((q) => (
              <tr key={q.symbol}>
                <td>
                  <div className="font-bold">{q.symbol}</div>
                  <div className="faint text-[0.72rem]">{q.underlying} perpetual</div>
                </td>
                <td className="text-right text-[0.95rem] font-bold tabular-nums">{price(q.mark)}</td>
                <td className={`text-right font-semibold tabular-nums ${(q.change_24h_pct ?? 0) >= 0 ? "up" : "down"}`}>{pct(q.change_24h_pct)}</td>
                <td>
                  <Sparkline values={state.marks[q.symbol] ?? []} width={110} height={26} />
                </td>
                <td className="text-right tabular-nums">{price(q.bid)}</td>
                <td className="text-right tabular-nums">{price(q.ask)}</td>
                <td className="faint text-right tabular-nums">
                  {price(q.low_24h)} – {price(q.high_24h)}
                </td>
                <td className="text-right tabular-nums">{usd(q.volume_usd, { compact: true })}</td>
                <td className="text-right tabular-nums">{usd(q.open_interest_usd, { compact: true })}</td>
                <td className="text-right tabular-nums">{q.funding_rate_pct === null ? "–" : `${q.funding_rate_pct.toFixed(4)}%`}</td>
                <td className="text-right">
                  <button className="btn btn-sm" onClick={() => openTicket({ symbol: q.symbol })}>
                    <Icon name="plus" size={13} /> Order
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}
