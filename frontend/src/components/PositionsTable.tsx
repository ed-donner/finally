import { formatPercent, formatPrice, formatQuantity, formatSignedUsd, formatUsd, trendClass } from "@/lib/format";
import type { Position } from "@/lib/types";

export default function PositionsTable({
  positions,
  onSelect,
}: {
  positions: Position[];
  onSelect: (ticker: string) => void;
}) {
  if (positions.length === 0) {
    return (
      <p data-testid="positions-empty" className="px-3 py-6 text-center text-xs text-muted">
        You hold only cash. Positions show up here after your first buy.
      </p>
    );
  }
  return (
    <table data-testid="positions-table" className="num w-full text-[13px]">
      <thead className="sticky top-0 bg-panel text-[11px] text-muted">
        <tr className="border-b border-line">
          <th className="py-1 pl-3 text-left font-normal">Symbol</th>
          <th className="py-1 text-right font-normal">Qty</th>
          <th className="py-1 text-right font-normal">Avg cost</th>
          <th className="py-1 text-right font-normal">Price</th>
          <th className="py-1 text-right font-normal">Market value</th>
          <th className="py-1 text-right font-normal">Unrealized P&amp;L</th>
          <th className="py-1 pr-3 text-right font-normal">Return</th>
        </tr>
      </thead>
      <tbody>
        {positions.map((p) => (
          <tr
            key={p.ticker}
            data-testid={`position-row-${p.ticker}`}
            className="cursor-pointer border-b border-line/60 hover:bg-raised"
            onClick={() => onSelect(p.ticker)}
          >
            <td className="py-1.5 pl-3 font-semibold">{p.ticker}</td>
            <td className="text-right" data-testid={`position-qty-${p.ticker}`}>
              {formatQuantity(p.quantity)}
            </td>
            <td className="text-right">{formatPrice(p.avg_cost)}</td>
            <td className="text-right">{formatPrice(p.current_price)}</td>
            <td className="text-right">{formatUsd(p.market_value)}</td>
            <td className={`text-right ${trendClass(p.unrealized_pnl)}`}>{formatSignedUsd(p.unrealized_pnl)}</td>
            <td className={`pr-3 text-right ${trendClass(p.unrealized_pnl_percent)}`}>
              {formatPercent(p.unrealized_pnl_percent)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
