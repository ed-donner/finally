import { formatPercent, formatSignedUsd, formatUsd, trendClass } from "@/lib/format";
import type { ConnectionStatus as Status } from "@/lib/types";
import ConnectionStatus from "./ConnectionStatus";

const STARTING_CASH = 10000;

export default function Header({
  totalValue,
  cash,
  unrealizedPnl,
  status,
  loaded,
}: {
  totalValue: number;
  cash: number;
  unrealizedPnl: number;
  status: Status;
  loaded: boolean;
}) {
  const allTime = totalValue - STARTING_CASH;
  return (
    <header className="flex h-14 shrink-0 items-center gap-8 border-b border-line bg-panel px-4">
      <div className="flex items-baseline gap-2">
        <span className="text-lg font-bold tracking-tight text-fg">
          Fin<span className="text-accent">Ally</span>
        </span>
        <span className="hidden text-xs text-muted md:inline">AI trading workstation</span>
      </div>

      <div className="flex items-baseline gap-3">
        <span className="text-xs text-muted">Portfolio value</span>
        <span data-testid="header-total-value" className="num text-2xl font-semibold text-accent">
          {loaded ? formatUsd(totalValue) : "—"}
        </span>
        {loaded && (
          <span className={`num text-xs ${trendClass(allTime)}`}>
            {formatSignedUsd(allTime)} ({formatPercent((allTime / STARTING_CASH) * 100)})
          </span>
        )}
      </div>

      <div className="hidden items-baseline gap-2 sm:flex">
        <span className="text-xs text-muted">Cash</span>
        <span data-testid="header-cash" className="num text-sm font-medium text-fg">
          {loaded ? formatUsd(cash) : "—"}
        </span>
      </div>

      <div className="hidden items-baseline gap-2 lg:flex">
        <span className="text-xs text-muted">Unrealized P&amp;L</span>
        <span data-testid="header-unrealized-pnl" className={`num text-sm font-medium ${trendClass(unrealizedPnl)}`}>
          {loaded ? formatSignedUsd(unrealizedPnl) : "—"}
        </span>
      </div>

      <div className="ml-auto">
        <ConnectionStatus status={status} />
      </div>
    </header>
  );
}
