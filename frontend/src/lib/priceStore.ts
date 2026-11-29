"use client";

import { useSyncExternalStore } from "react";
import { nextConnectionStatus } from "./connection";
import type { ConnectionStatus, PriceMap, PriceUpdate } from "./types";

export interface PricePoint {
  time: number; // unix seconds
  value: number;
}

export const MAX_HISTORY = 1200;

/**
 * Append a tick to a per-ticker series, ignoring duplicate/out-of-order
 * timestamps (lightweight-charts requires strictly increasing time).
 */
export function appendPoint(series: PricePoint[], point: PricePoint, max = MAX_HISTORY): PricePoint[] {
  const last = series[series.length - 1];
  if (last && point.time <= last.time) {
    if (last.value === point.value) return series;
    // Same timestamp but new value: replace last point.
    if (point.time === last.time) return [...series.slice(0, -1), point];
    return series;
  }
  const next = series.length >= max ? series.slice(series.length - max + 1) : series.slice();
  next.push(point);
  return next;
}

interface State {
  prices: PriceMap;
  history: Record<string, PricePoint[]>;
  status: ConnectionStatus;
}

type Listener = () => void;

/** Single client-side store fed by one EventSource on /api/stream/prices. */
class PriceStore {
  private state: State = { prices: {}, history: {}, status: "reconnecting" };
  private listeners = new Set<Listener>();
  private es: EventSource | null = null;
  private refs = 0;

  subscribe = (l: Listener) => {
    this.listeners.add(l);
    return () => {
      this.listeners.delete(l);
    };
  };

  getState = () => this.state;

  private set(partial: Partial<State>) {
    this.state = { ...this.state, ...partial };
    this.listeners.forEach((l) => l());
  }

  ingest(payload: Record<string, PriceUpdate>) {
    const prices: PriceMap = { ...this.state.prices };
    const history = { ...this.state.history };
    for (const [ticker, u] of Object.entries(payload)) {
      if (!u || typeof u.price !== "number") continue;
      prices[ticker] = u;
      history[ticker] = appendPoint(history[ticker] ?? [], { time: u.timestamp, value: u.price });
    }
    this.set({ prices, history });
  }

  connect() {
    this.refs++;
    if (this.es || typeof window === "undefined" || typeof EventSource === "undefined") return;
    const es = new EventSource("/api/stream/prices");
    this.es = es;
    es.onopen = () => this.set({ status: nextConnectionStatus(this.state.status, "open", es.readyState) });
    es.onerror = () => this.set({ status: nextConnectionStatus(this.state.status, "error", es.readyState) });
    es.onmessage = (ev) => {
      try {
        this.ingest(JSON.parse(ev.data));
      } catch {
        // ignore malformed frames
      }
    };
  }

  disconnect() {
    this.refs = Math.max(0, this.refs - 1);
    if (this.refs === 0 && this.es) {
      this.es.close();
      this.es = null;
    }
  }
}

export const priceStore = new PriceStore();

const serverState: State = { prices: {}, history: {}, status: "reconnecting" };

export function usePriceState<T>(selector: (s: State) => T): T {
  return useSyncExternalStore(
    priceStore.subscribe,
    () => selector(priceStore.getState()),
    () => selector(serverState),
  );
}
