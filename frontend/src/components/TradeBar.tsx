"use client";

import { useEffect, useState } from "react";

export type TradeResult = { ok: true; message: string } | { ok: false; error: string };

interface Props {
  ticker: string;
  onTickerChange: (t: string) => void;
  onTrade: (ticker: string, quantity: number, side: "buy" | "sell") => Promise<TradeResult>;
}

export default function TradeBar({ ticker, onTickerChange, onTrade }: Props) {
  const [qty, setQty] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!notice) return;
    const t = setTimeout(() => setNotice(null), 3500);
    return () => clearTimeout(t);
  }, [notice]);

  const submit = async (side: "buy" | "sell") => {
    const t = ticker.trim().toUpperCase();
    const q = Number(qty);
    setNotice(null);
    if (!t) return setError("Enter a ticker");
    if (!qty.trim() || !Number.isFinite(q) || q <= 0) return setError("Enter a quantity greater than 0");
    setBusy(true);
    const result = await onTrade(t, q, side);
    setBusy(false);
    if (result.ok) {
      setError(null);
      setNotice(result.message);
    } else {
      setError(result.error);
    }
  };

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        submit("buy");
      }}
      className="flex flex-wrap items-center gap-2 px-3 py-2 border-t border-ink-700 bg-ink-900/60"
    >
      <span className="text-[9px] font-mono uppercase tracking-[0.18em] text-accent-yellow mr-1">Order</span>
      <input
        data-testid="trade-ticker"
        value={ticker}
        onChange={(e) => onTickerChange(e.target.value.toUpperCase())}
        placeholder="TICKER"
        maxLength={6}
        className="input w-24 uppercase"
      />
      <input
        data-testid="trade-quantity"
        value={qty}
        onChange={(e) => setQty(e.target.value)}
        placeholder="QTY"
        inputMode="decimal"
        className="input w-24"
      />
      <span className="text-[9px] font-mono uppercase tracking-[0.14em] text-mute-dim">MKT</span>
      <button
        data-testid="trade-buy"
        type="button"
        disabled={busy}
        onClick={() => submit("buy")}
        className="btn bg-up/15 text-up border border-up/50 hover:bg-up/25"
      >
        Buy
      </button>
      <button
        data-testid="trade-sell"
        type="button"
        disabled={busy}
        onClick={() => submit("sell")}
        className="btn bg-down/15 text-down border border-down/50 hover:bg-down/25"
      >
        Sell
      </button>
      {error && (
        <span data-testid="trade-error" className="font-mono text-[11px] text-down">
          {error}
        </span>
      )}
      {notice && !error && <span className="font-mono text-[11px] text-up">{notice}</span>}
    </form>
  );
}
