"use client";

import dynamic from "next/dynamic";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { formatPercent, formatPrice, trendClass } from "@/lib/format";
import { useMarketStream } from "@/lib/marketStream";
import { livePositions, portfolioTotals } from "@/lib/portfolio";
import type { Portfolio, Side, Snapshot, WatchlistEntry } from "@/lib/types";
import ChatPanel from "./ChatPanel";
import Header from "./Header";
import Heatmap from "./Heatmap";
import Panel from "./Panel";
import PositionsTable from "./PositionsTable";
import TradeBar from "./TradeBar";
import Watchlist from "./Watchlist";

// Canvas charts are client-only.
const PriceChart = dynamic(() => import("./PriceChart"), { ssr: false });
const PnlChart = dynamic(() => import("./PnlChart"), { ssr: false });

const EMPTY_PORTFOLIO: Portfolio = { cash_balance: 0, total_value: 0, unrealized_pnl: 0, positions: [] };
const HISTORY_REFRESH_MS = 30_000;

const loadChatHistory = () => api.getChatHistory().then((r) => r.messages);

export default function Terminal() {
  const { prices, history, status } = useMarketStream();
  const [portfolio, setPortfolio] = useState<Portfolio>(EMPTY_PORTFOLIO);
  const [loaded, setLoaded] = useState(false);
  const [watchlist, setWatchlist] = useState<WatchlistEntry[]>([]);
  const [snapshots, setSnapshots] = useState<Snapshot[]>([]);
  const [selected, setSelected] = useState<string | null>(null);

  const refreshPortfolio = useCallback(async () => {
    const p = await api.getPortfolio();
    setPortfolio(p);
    setLoaded(true);
  }, []);
  const refreshWatchlist = useCallback(async () => {
    const w = await api.getWatchlist();
    setWatchlist(w.tickers);
  }, []);
  const refreshHistory = useCallback(async () => {
    const h = await api.getHistory();
    setSnapshots(h.snapshots);
  }, []);

  useEffect(() => {
    refreshPortfolio().catch(() => {});
    refreshWatchlist().catch(() => {});
    refreshHistory().catch(() => {});
    const timer = setInterval(() => refreshHistory().catch(() => {}), HISTORY_REFRESH_MS);
    return () => clearInterval(timer);
  }, [refreshPortfolio, refreshWatchlist, refreshHistory]);

  // Default the chart to the first watched ticker.
  useEffect(() => {
    if (!selected && watchlist.length > 0) setSelected(watchlist[0].ticker);
  }, [selected, watchlist]);

  const positions = useMemo(() => livePositions(portfolio.positions, prices), [portfolio.positions, prices]);
  const totals = useMemo(() => portfolioTotals(portfolio, positions), [portfolio, positions]);

  const handleTrade = useCallback(
    async (ticker: string, side: Side, quantity: number) => {
      const res = await api.trade(ticker, side, quantity);
      setPortfolio(res.portfolio);
      refreshHistory().catch(() => {});
      return res.trade;
    },
    [refreshHistory],
  );

  const handleAdd = useCallback(
    async (ticker: string) => {
      await api.addTicker(ticker);
      await refreshWatchlist();
      setSelected(ticker);
    },
    [refreshWatchlist],
  );

  const handleRemove = useCallback(
    async (ticker: string) => {
      await api.removeTicker(ticker);
      setWatchlist((w) => w.filter((e) => e.ticker !== ticker));
      if (selected === ticker) setSelected(null);
      await refreshWatchlist();
    },
    [refreshWatchlist, selected],
  );

  const handleChatActions = useCallback(() => {
    refreshPortfolio().catch(() => {});
    refreshWatchlist().catch(() => {});
    refreshHistory().catch(() => {});
  }, [refreshPortfolio, refreshWatchlist, refreshHistory]);

  const selectedLive = selected ? prices[selected] : undefined;
  const selectedFallback = watchlist.find((w) => w.ticker === selected);
  const selectedPrice = selectedLive?.price ?? selectedFallback?.price ?? null;
  const selectedChange = selectedLive?.session_change_percent ?? selectedFallback?.session_change_percent ?? null;

  return (
    <div className="flex h-screen min-h-[640px] flex-col">
      <Header
        totalValue={totals.totalValue}
        cash={totals.cash}
        unrealizedPnl={totals.unrealizedPnl}
        status={status}
        loaded={loaded}
      />
      <div className="flex min-h-0 flex-1">
        <main className="grid min-h-0 min-w-0 flex-1 grid-cols-1 gap-1.5 overflow-y-auto p-1.5 md:grid-cols-[300px_1fr] md:overflow-hidden">
          <div className="min-h-[360px] md:min-h-0">
            <Watchlist
              entries={watchlist}
              prices={prices}
              history={history}
              selected={selected}
              onSelect={setSelected}
              onAdd={handleAdd}
              onRemove={handleRemove}
            />
          </div>

          <div className="flex min-h-0 min-w-0 flex-col gap-1.5">
            <TradeBar defaultTicker={selected} livePrice={(t) => prices[t]?.price} onTrade={handleTrade} />

            <Panel
              testId="main-chart"
              dataTicker={selected ?? undefined}
              className="min-h-[220px] flex-[3]"
              title={<span data-testid="main-chart-ticker">{selected ?? "Select a ticker"}</span>}
              aside={
                selected && (
                  <>
                    <span className="num text-sm text-fg">{formatPrice(selectedPrice)}</span>
                    <span className={`num ${trendClass(selectedChange)}`}>{formatPercent(selectedChange)} today</span>
                  </>
                )
              }
            >
              <PriceChart ticker={selected} points={(selected && history[selected]) || []} />
            </Panel>

            <div className="grid min-h-[200px] flex-[2] grid-cols-1 gap-1.5 lg:grid-cols-2">
              <Panel testId="heatmap" title="Portfolio heatmap" aside={<span>Size = weight, color = P&amp;L %</span>}>
                <Heatmap positions={positions} />
              </Panel>
              <Panel testId="pnl-chart" title="Portfolio value" aside={<span>{snapshots.length} snapshots</span>}>
                <PnlChart snapshots={snapshots} />
              </Panel>
            </div>

            <Panel
              title="Positions"
              aside={<span>{positions.length} open</span>}
              className="min-h-[140px] flex-[1.5]"
              bodyClassName="overflow-y-auto"
            >
              <PositionsTable positions={positions} onSelect={setSelected} />
            </Panel>
          </div>
        </main>

        <ChatPanel loadHistory={loadChatHistory} send={api.chat} onActions={handleChatActions} />
      </div>
    </div>
  );
}
