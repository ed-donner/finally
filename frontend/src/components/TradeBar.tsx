"use client";

import { useEffect, useState } from "react";
import { formatPrice, formatQuantity } from "@/lib/format";
import type { Side, Trade } from "@/lib/types";

export default function TradeBar({
  defaultTicker,
  livePrice,
  onTrade,
}: {
  defaultTicker: string | null;
  livePrice: (ticker: string) => number | undefined;
  onTrade: (ticker: string, side: Side, quantity: number) => Promise<Trade>;
}) {
  const [ticker, setTicker] = useState(defaultTicker ?? "");
  const [quantity, setQuantity] = useState("1");
  const [busy, setBusy] = useState<Side | null>(null);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);

  // Clicking a ticker elsewhere pre-fills the order ticket.
  useEffect(() => {
    if (defaultTicker) setTicker(defaultTicker);
  }, [defaultTicker]);

  const symbol = ticker.trim().toUpperCase();
  const qty = Number(quantity);
  const price = symbol ? livePrice(symbol) : undefined;
  const valid = symbol.length > 0 && Number.isFinite(qty) && qty > 0;

  async function submit(side: Side) {
    if (!valid) {
      setResult({ ok: false, text: "Enter a ticker and a quantity above 0." });
      return;
    }
    setBusy(side);
    setResult(null);
    try {
      const trade = await onTrade(symbol, side, qty);
      setResult({
        ok: true,
        text: `${trade.side === "buy" ? "Bought" : "Sold"} ${formatQuantity(trade.quantity)} ${trade.ticker} at $${formatPrice(trade.price)}`,
      });
    } catch (err) {
      setResult({ ok: false, text: err instanceof Error ? err.message : "Trade failed" });
    } finally {
      setBusy(null);
    }
  }

  return (
    <form
      className="flex flex-wrap items-center gap-2 border border-line bg-panel px-3 py-2"
      onSubmit={(e) => {
        e.preventDefault();
        submit("buy");
      }}
      aria-label="Market order"
    >
      <span className="text-[13px] font-semibold">Market order</span>
      <label className="flex items-center gap-1.5 text-xs text-muted">
        Ticker
        <input
          data-testid="trade-ticker"
          value={ticker}
          onChange={(e) => setTicker(e.target.value.toUpperCase())}
          maxLength={10}
          className="w-20 border border-line bg-ink px-2 py-1 text-[13px] uppercase text-fg"
        />
      </label>
      <label className="flex items-center gap-1.5 text-xs text-muted">
        Shares
        <input
          data-testid="trade-quantity"
          type="number"
          inputMode="decimal"
          min="0"
          step="any"
          value={quantity}
          onChange={(e) => setQuantity(e.target.value)}
          className="num w-20 border border-line bg-ink px-2 py-1 text-[13px] text-fg"
        />
      </label>
      <span className="num w-36 text-xs text-muted" data-testid="trade-estimate">
        {price != null && valid ? `≈ $${formatPrice(price * qty)} at ${formatPrice(price)}` : ""}
      </span>
      <button
        type="button"
        data-testid="trade-buy"
        disabled={busy !== null}
        onClick={() => submit("buy")}
        className="bg-up/90 px-4 py-1 text-[13px] font-semibold text-ink hover:bg-up disabled:opacity-50"
      >
        {busy === "buy" ? "Buying…" : "Buy"}
      </button>
      <button
        type="button"
        data-testid="trade-sell"
        disabled={busy !== null}
        onClick={() => submit("sell")}
        className="bg-down/90 px-4 py-1 text-[13px] font-semibold text-ink hover:bg-down disabled:opacity-50"
      >
        {busy === "sell" ? "Selling…" : "Sell"}
      </button>
      {result && (
        <span
          role={result.ok ? "status" : "alert"}
          data-testid={result.ok ? "trade-success" : "trade-error"}
          className={`text-xs ${result.ok ? "text-up" : "text-down"}`}
        >
          {result.text}
        </span>
      )}
    </form>
  );
}
