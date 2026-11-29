"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import ChatPanel from "./ChatPanel";
import Header from "./Header";
import Heatmap from "./Heatmap";
import MainChart from "./MainChart";
import PnlChart from "./PnlChart";
import PositionsTable from "./PositionsTable";
import TradeBar, { type TradeResult } from "./TradeBar";
import Watchlist from "./Watchlist";
import { api, ApiError } from "@/lib/api";
import { fmtPrice, fmtQty } from "@/lib/format";
import { computeLivePortfolio } from "@/lib/portfolio";
import { priceStore, usePriceState } from "@/lib/priceStore";
import type { ChatAction, Portfolio, Snapshot, WatchlistEntry } from "@/lib/types";

const HISTORY_REFRESH_MS = 30_000;

const errMsg = (e: unknown) => (e instanceof ApiError || e instanceof Error ? e.message : "Request failed");

export default function Dashboard() {
  const prices = usePriceState((s) => s.prices);
  const history = usePriceState((s) => s.history);
  const status = usePriceState((s) => s.status);

  const [portfolio, setPortfolio] = useState<Portfolio | null>(null);
  const [snapshots, setSnapshots] = useState<Snapshot[]>([]);
  const [watchlist, setWatchlist] = useState<WatchlistEntry[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [tradeTicker, setTradeTicker] = useState("");
  const [chatOpen, setChatOpen] = useState(true);

  const loadPortfolio = useCallback(() => api.portfolio().then(setPortfolio).catch(() => {}), []);
  const loadHistory = useCallback(() => api.history().then(setSnapshots).catch(() => {}), []);
  const loadWatchlist = useCallback(
    () =>
      api
        .watchlist()
        .then((w) => {
          setWatchlist(w);
          setSelected((cur) => cur ?? w[0]?.ticker ?? null);
        })
        .catch(() => {}),
    [],
  );

  useEffect(() => {
    priceStore.connect();
    loadPortfolio();
    loadHistory();
    loadWatchlist();
    const t = setInterval(loadHistory, HISTORY_REFRESH_MS);
    return () => {
      clearInterval(t);
      priceStore.disconnect();
    };
  }, [loadPortfolio, loadHistory, loadWatchlist]);

  // Live valuation between fetches: cash + Σ qty × live price.
  const live = useMemo(() => (portfolio ? computeLivePortfolio(portfolio, prices) : null), [portfolio, prices]);

  const select = useCallback((t: string) => {
    setSelected(t);
    setTradeTicker(t);
  }, []);

  const addTicker = async (t: string) => {
    try {
      await api.addWatchlist(t);
      await loadWatchlist();
      setSelected(t);
      return null;
    } catch (e) {
      return errMsg(e);
    }
  };

  const removeTicker = async (t: string) => {
    setWatchlist((w) => w.filter((e) => e.ticker !== t));
    try {
      await api.removeWatchlist(t);
    } catch {
      // ignore; refetch reconciles
    }
    await loadWatchlist();
    setSelected((cur) => (cur === t ? null : cur));
  };

  const trade = async (ticker: string, quantity: number, side: "buy" | "sell"): Promise<TradeResult> => {
    try {
      const res = await api.trade(ticker, quantity, side);
      setPortfolio(res.portfolio);
      loadHistory();
      const t = res.trade;
      return {
        ok: true,
        message: `${t.side === "buy" ? "Bought" : "Sold"} ${fmtQty(t.quantity)} ${t.ticker} @ ${fmtPrice(t.price)}`,
      };
    } catch (e) {
      return { ok: false, error: errMsg(e) };
    }
  };

  const onChatActions = useCallback(
    (actions: ChatAction[]) => {
      loadPortfolio();
      loadHistory();
      if (actions.some((a) => a.type === "watchlist")) loadWatchlist();
    },
    [loadPortfolio, loadHistory, loadWatchlist],
  );

  return (
    <div className="flex flex-col min-h-screen lg:h-screen lg:overflow-hidden">
      <Header
        totalValue={live?.total_value ?? null}
        cash={live?.cash_balance ?? null}
        unrealizedPnl={live?.unrealized_pnl ?? null}
        status={status}
      />
      <div className="flex-1 min-h-0 flex flex-col lg:flex-row gap-1.5 p-1.5">
        <div className="lg:w-[340px] shrink-0 h-[420px] lg:h-auto min-h-0">
          <Watchlist
            entries={watchlist}
            prices={prices}
            history={history}
            selected={selected}
            onSelect={select}
            onAdd={addTicker}
            onRemove={removeTicker}
          />
        </div>
        <main className="flex-1 min-w-0 min-h-0 grid gap-1.5 grid-rows-[380px_300px_auto] lg:grid-rows-[minmax(0,1.15fr)_minmax(0,0.85fr)_minmax(0,0.9fr)]">
          <MainChart ticker={selected} />
          <div className="grid grid-cols-1 md:grid-cols-2 gap-1.5 min-h-0">
            <Heatmap positions={live?.positions ?? []} onSelect={select} />
            <PnlChart snapshots={snapshots} />
          </div>
          <section className="panel min-h-[220px] lg:min-h-0">
            <div className="panel-title">
              <span>
                <span className="tag">◆</span> Positions
              </span>
              <span className="text-mute-dim">{live?.positions.length ?? 0} open</span>
            </div>
            <PositionsTable positions={live?.positions ?? []} onSelect={select} />
            <TradeBar ticker={tradeTicker} onTickerChange={setTradeTicker} onTrade={trade} />
          </section>
        </main>
        <div className="shrink-0 h-[520px] lg:h-auto min-h-0">
          <ChatPanel open={chatOpen} onToggle={() => setChatOpen((o) => !o)} onActions={onChatActions} />
        </div>
      </div>
    </div>
  );
}
