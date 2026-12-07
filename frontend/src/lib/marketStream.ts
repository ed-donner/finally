"use client";

import { useEffect, useRef, useState } from "react";
import type { ConnectionStatus, PriceMap, PriceUpdate } from "./types";

export interface PricePoint {
  time: number; // whole Unix seconds (Lightweight Charts needs unique ascending times)
  value: number;
}

export type PriceHistory = Record<string, PricePoint[]>;

export const MAX_HISTORY = 600;

/** Appends each ticker's new tick to its history; one point per second (the last tick wins). */
export function appendHistory(history: PriceHistory, prev: PriceMap, next: PriceMap): PriceHistory {
  let changed = false;
  const out: PriceHistory = { ...history };
  for (const [ticker, update] of Object.entries(next)) {
    const before = prev[ticker];
    if (before && before.timestamp === update.timestamp && before.price === update.price) continue;
    const time = Math.floor(update.timestamp);
    const points = out[ticker] ?? [];
    const last = points[points.length - 1];
    let updated: PricePoint[];
    if (last && time <= last.time) {
      updated = [...points.slice(0, -1), { time: last.time, value: update.price }];
    } else {
      updated = [...points, { time, value: update.price }];
      if (updated.length > MAX_HISTORY) updated = updated.slice(updated.length - MAX_HISTORY);
    }
    out[ticker] = updated;
    changed = true;
  }
  return changed ? out : history;
}

/** Maps EventSource state to the header's connection status. */
export function statusFromEventSource(readyState: number): ConnectionStatus {
  // EventSource.CONNECTING = 0 (browser is retrying), CLOSED = 2 (gave up)
  return readyState === 2 ? "disconnected" : "reconnecting";
}

export interface MarketStream {
  prices: PriceMap;
  history: PriceHistory;
  status: ConnectionStatus;
}

export function useMarketStream(url = "/api/stream/prices"): MarketStream {
  const [state, setState] = useState<{ prices: PriceMap; history: PriceHistory }>({ prices: {}, history: {} });
  const [status, setStatus] = useState<ConnectionStatus>("connecting");
  const esRef = useRef<EventSource | null>(null);

  useEffect(() => {
    const es = new EventSource(url);
    esRef.current = es;
    es.onopen = () => setStatus("connected");
    es.onerror = () => setStatus(statusFromEventSource(es.readyState));
    es.onmessage = (event: MessageEvent<string>) => {
      let data: Record<string, PriceUpdate>;
      try {
        data = JSON.parse(event.data);
      } catch {
        return;
      }
      setStatus("connected");
      setState((s) => ({
        prices: data, // each event carries every tracked ticker
        history: appendHistory(s.history, s.prices, data),
      }));
    };
    return () => {
      es.close();
      esRef.current = null;
    };
  }, [url]);

  return { prices: state.prices, history: state.history, status };
}
