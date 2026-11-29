import { fmtMoney, fmtPct, fmtPrice, fmtQty, fmtSignedMoney, signClass } from "@/lib/format";
import type { Position } from "@/lib/types";

interface Props {
  positions: Position[];
  onSelect?: (ticker: string) => void;
}

export default function PositionsTable({ positions, onSelect }: Props) {
  return (
    <div className="overflow-auto min-h-0 flex-1">
      <table data-testid="positions-table" className="w-full font-mono text-[11.5px]">
        <thead className="sticky top-0 bg-ink-850 z-10">
          <tr className="text-[9px] uppercase tracking-[0.14em] text-mute-dim">
            <th className="text-left font-normal px-3 py-1.5">Sym</th>
            <th className="text-right font-normal px-3">Qty</th>
            <th className="text-right font-normal px-3">Avg Cost</th>
            <th className="text-right font-normal px-3">Last</th>
            <th className="text-right font-normal px-3">Mkt Value</th>
            <th className="text-right font-normal px-3">Unrl P&L</th>
            <th className="text-right font-normal px-3">%</th>
            <th className="text-right font-normal px-3">Wt</th>
          </tr>
        </thead>
        <tbody>
          {positions.map((p) => (
            <tr
              key={p.ticker}
              data-testid={`position-row-${p.ticker}`}
              onClick={() => onSelect?.(p.ticker)}
              className="border-t border-ink-800 hover:bg-ink-800 cursor-pointer"
            >
              <td className="px-3 py-1.5 font-semibold text-mute-bright">{p.ticker}</td>
              <td className="px-3 text-right">{fmtQty(p.quantity)}</td>
              <td className="px-3 text-right text-mute">{fmtPrice(p.avg_cost)}</td>
              <td className="px-3 text-right text-mute-bright">{fmtPrice(p.current_price)}</td>
              <td className="px-3 text-right">{fmtMoney(p.market_value)}</td>
              <td className={`px-3 text-right ${signClass(p.unrealized_pnl)}`}>{fmtSignedMoney(p.unrealized_pnl)}</td>
              <td className={`px-3 text-right ${signClass(p.unrealized_pnl_percent)}`}>
                {fmtPct(p.unrealized_pnl_percent)}
              </td>
              <td className="px-3 text-right text-mute">{(p.weight * 100).toFixed(1)}%</td>
            </tr>
          ))}
          {positions.length === 0 && (
            <tr>
              <td colSpan={8} className="px-3 py-6 text-center text-mute-dim">
                No open positions — use the trade bar or ask the AI to place an order.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
