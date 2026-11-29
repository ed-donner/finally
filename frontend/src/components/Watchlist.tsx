"use client";

import { useState } from "react";
import FlashPrice from "./FlashPrice";
import Sparkline from "./Sparkline";
import { fmtPct, signClass } from "@/lib/format";
import { dailyChangePercent } from "@/lib/portfolio";
import type { PricePoint } from "@/lib/priceStore";
import type { PriceMap, WatchlistEntry } from "@/lib/types";

interface Props {
  entries: WatchlistEntry[];
  prices: PriceMap;
  history: Record<string, PricePoint[]>;
  selected: string | null;
  onSelect: (ticker: string) => void;
  onAdd: (ticker: string) => Promise<string | null>; // resolves to error message or null
  onRemove: (ticker: string) => void;
}

export default function Watchlist({ entries, prices, history, selected, onSelect, onAdd, onRemove }: Props) {
  const [input, setInput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const t = input.trim().toUpperCase();
    if (!t) return;
    setBusy(true);
    const err = await onAdd(t);
    setBusy(false);
    setError(err);
    if (!err) setInput("");
  };

  return (
    <section className="panel h-full" data-testid="watchlist">
      <div className="panel-title">
        <span>
          <span className="tag">◆</span> Watchlist
        </span>
        <span className="text-mute-dim">{entries.length}/20</span>
      </div>
      <div className="grid grid-cols-[1fr_auto_auto_auto_18px] gap-x-3 px-3 py-1.5 text-[9px] font-mono uppercase tracking-[0.14em] text-mute-dim border-b border-ink-700">
        <span>Sym</span>
        <span className="text-right">Last</span>
        <span className="text-right w-[58px]">Day %</span>
        <span className="w-[72px]" />
        <span />
      </div>
      <ul className="flex-1 overflow-y-auto min-h-0">
        {entries.map((e) => {
          const live = prices[e.ticker];
          const price = live?.price ?? e.price;
          const open = live?.session_open ?? e.session_open;
          const day = dailyChangePercent(price, open);
          const isSel = selected === e.ticker;
          const color = day == null ? "#7d8590" : day >= 0 ? "#22c55e" : "#ef4444";
          return (
            <li
              key={e.ticker}
              data-testid={`watchlist-row-${e.ticker}`}
              onClick={() => onSelect(e.ticker)}
              className={`group grid grid-cols-[1fr_auto_auto_auto_18px] items-center gap-x-3 px-3 h-10 cursor-pointer border-b border-ink-800 border-l-2 transition-colors ${
                isSel ? "bg-accent-blue/10 border-l-accent-blue" : "border-l-transparent hover:bg-ink-800"
              }`}
            >
              <span className={`font-mono text-[12px] font-semibold ${isSel ? "text-accent-blue" : "text-mute-bright"}`}>
                {e.ticker}
              </span>
              <FlashPrice
                price={price}
                testId={`watchlist-price-${e.ticker}`}
                className="font-mono text-[12px] text-right text-mute-bright"
              />
              <span className={`font-mono text-[11px] text-right w-[58px] ${signClass(day)}`}>{fmtPct(day)}</span>
              <Sparkline points={history[e.ticker] ?? []} color={color} />
              <button
                type="button"
                data-testid={`watchlist-remove-${e.ticker}`}
                aria-label={`Remove ${e.ticker}`}
                onClick={(ev) => {
                  ev.stopPropagation();
                  onRemove(e.ticker);
                }}
                className="text-mute-dim hover:text-down text-[14px] leading-none opacity-40 group-hover:opacity-100 transition-opacity"
              >
                ×
              </button>
            </li>
          );
        })}
        {entries.length === 0 && (
          <li className="px-3 py-6 text-center font-mono text-[11px] text-mute-dim">Watchlist is empty</li>
        )}
      </ul>
      <form onSubmit={submit} className="p-2 border-t border-ink-700 flex flex-col gap-1.5">
        <div className="flex gap-1.5">
          <input
            data-testid="watchlist-add-input"
            value={input}
            onChange={(e) => setInput(e.target.value.toUpperCase())}
            placeholder="ADD SYMBOL"
            maxLength={6}
            className="input flex-1 min-w-0 uppercase"
          />
          <button data-testid="watchlist-add-button" type="submit" disabled={busy} className="btn btn-purple">
            Add
          </button>
        </div>
        {error && <p className="font-mono text-[10px] text-down">{error}</p>}
      </form>
    </section>
  );
}
