"use client";

import { useState, type FormEvent } from "react";
import { formatPercent, formatPrice, trendClass } from "@/lib/format";
import type { PriceHistory } from "@/lib/marketStream";
import type { PriceMap, WatchlistEntry } from "@/lib/types";
import { usePriceFlash } from "@/lib/usePriceFlash";
import Panel from "./Panel";
import Sparkline from "./Sparkline";

function WatchlistRow({
  entry,
  live,
  points,
  selected,
  onSelect,
  onRemove,
}: {
  entry: WatchlistEntry;
  live: PriceMap[string] | undefined;
  points: PriceHistory[string] | undefined;
  selected: boolean;
  onSelect: (ticker: string) => void;
  onRemove: (ticker: string) => void;
}) {
  const price = live?.price ?? entry.price;
  const change = live?.session_change_percent ?? entry.session_change_percent;
  const flash = usePriceFlash(price);
  const t = entry.ticker;

  return (
    <li
      data-testid={`watchlist-row-${t}`}
      data-selected={selected || undefined}
      className={`group relative grid cursor-pointer grid-cols-[3.5rem_1fr_auto_4.25rem] items-center gap-2 border-b border-line/60 py-1.5 pl-3 pr-2 text-[13px] hover:bg-raised ${
        selected ? "bg-raised" : ""
      }`}
      onClick={() => onSelect(t)}
    >
      {selected && <span className="absolute inset-y-0 left-0 w-0.5 bg-accent" aria-hidden="true" />}
      <button
        type="button"
        className="text-left font-semibold text-fg focus-visible:outline-offset-2"
        aria-pressed={selected}
        onClick={(e) => {
          e.stopPropagation();
          onSelect(t);
        }}
      >
        {t}
      </button>
      <Sparkline points={points} />
      <span
        data-testid={`watchlist-price-${t}`}
        className={`price-cell num rounded-sm px-1 text-right text-fg ${flash ? `flash-${flash}` : ""}`}
      >
        {formatPrice(price)}
      </span>
      <span className="flex items-center justify-end gap-1">
        <span data-testid={`watchlist-change-${t}`} className={`num text-right text-xs ${trendClass(change)}`}>
          {formatPercent(change)}
        </span>
        <button
          type="button"
          data-testid={`watchlist-remove-${t}`}
          aria-label={`Remove ${t} from watchlist`}
          className="w-4 text-muted opacity-0 hover:text-down focus-visible:opacity-100 group-hover:opacity-100"
          onClick={(e) => {
            e.stopPropagation();
            onRemove(t);
          }}
        >
          ×
        </button>
      </span>
    </li>
  );
}

export default function Watchlist({
  entries,
  prices,
  history,
  selected,
  onSelect,
  onAdd,
  onRemove,
}: {
  entries: WatchlistEntry[];
  prices: PriceMap;
  history: PriceHistory;
  selected: string | null;
  onSelect: (ticker: string) => void;
  onAdd: (ticker: string) => Promise<void>;
  onRemove: (ticker: string) => Promise<void>;
}) {
  const [input, setInput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const ticker = input.trim().toUpperCase();
    if (!ticker) return;
    setBusy(true);
    setError(null);
    try {
      await onAdd(ticker);
      setInput("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not add ticker");
    } finally {
      setBusy(false);
    }
  }

  async function remove(ticker: string) {
    setError(null);
    try {
      await onRemove(ticker);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not remove ticker");
    }
  }

  return (
    <Panel title="Watchlist" aside={<span>{entries.length} tickers</span>} testId="watchlist" className="h-full" bodyClassName="flex flex-col">
      <form onSubmit={submit} className="flex gap-1.5 border-b border-line p-2">
        <input
          data-testid="watchlist-add-input"
          aria-label="Ticker to add"
          value={input}
          onChange={(e) => setInput(e.target.value.toUpperCase())}
          placeholder="Add ticker, e.g. PYPL"
          maxLength={10}
          className="min-w-0 flex-1 border border-line bg-ink px-2 py-1 text-[13px] uppercase text-fg placeholder:normal-case placeholder:text-muted/70"
        />
        <button
          type="submit"
          data-testid="watchlist-add-button"
          disabled={busy || !input.trim()}
          className="border border-primary/60 px-2.5 text-xs font-medium text-primary hover:bg-primary/10 disabled:opacity-40"
        >
          Add
        </button>
      </form>
      {error && (
        <p data-testid="watchlist-error" role="alert" className="border-b border-line px-3 py-1.5 text-xs text-down">
          {error}
        </p>
      )}
      <div className="grid grid-cols-[3.5rem_1fr_auto_4.25rem] gap-2 border-b border-line py-1 pl-3 pr-2 text-[11px] text-muted">
        <span>Symbol</span>
        <span>Trend</span>
        <span className="text-right">Price</span>
        <span className="pr-5 text-right">Day</span>
      </div>
      <ul className="min-h-0 flex-1 overflow-y-auto">
        {entries.map((entry) => (
          <WatchlistRow
            key={entry.ticker}
            entry={entry}
            live={prices[entry.ticker]}
            points={history[entry.ticker]}
            selected={selected === entry.ticker}
            onSelect={onSelect}
            onRemove={remove}
          />
        ))}
        {entries.length === 0 && (
          <li className="px-3 py-6 text-center text-xs text-muted">Add a ticker above to start watching it.</li>
        )}
      </ul>
    </Panel>
  );
}
