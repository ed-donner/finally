import type {
  ChatMessage,
  ChatResponse,
  Portfolio,
  Side,
  Snapshot,
  TradeResponse,
  WatchlistEntry,
} from "./types";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

// FastAPI errors are {"detail": "..."} (400) or {"detail": [{msg, ...}]} (422).
function detailMessage(body: unknown, status: number): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: string };
    if (first?.msg) return first.msg;
  }
  return `Request failed (${status})`;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: init?.body ? { "Content-Type": "application/json", ...init?.headers } : init?.headers,
  });
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(detailMessage(body, res.status), res.status);
  return body as T;
}

export const api = {
  getPortfolio: () => request<Portfolio>("/api/portfolio"),
  trade: (ticker: string, side: Side, quantity: number) =>
    request<TradeResponse>("/api/portfolio/trade", {
      method: "POST",
      body: JSON.stringify({ ticker, side, quantity }),
    }),
  getHistory: () => request<{ snapshots: Snapshot[] }>("/api/portfolio/history"),
  getWatchlist: () => request<{ tickers: WatchlistEntry[] }>("/api/watchlist"),
  addTicker: (ticker: string) =>
    request<{ ticker: string }>("/api/watchlist", { method: "POST", body: JSON.stringify({ ticker }) }),
  removeTicker: (ticker: string) =>
    request<void>(`/api/watchlist/${encodeURIComponent(ticker)}`, { method: "DELETE" }),
  chat: (message: string) =>
    request<ChatResponse>("/api/chat", { method: "POST", body: JSON.stringify({ message }) }),
  getChatHistory: () => request<{ messages: ChatMessage[] }>("/api/chat/history"),
};

export function errorMessage(err: unknown): string {
  if (err instanceof Error) return err.message;
  return "Something went wrong";
}
