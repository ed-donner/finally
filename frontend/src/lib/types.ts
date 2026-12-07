// Mirrors the HTTP/SSE contract in planning/PLAN.md §6 and §8.

export type Direction = "up" | "down" | "flat";

export interface PriceUpdate {
  ticker: string;
  price: number;
  previous_price: number;
  timestamp: number; // Unix seconds
  change: number;
  change_percent: number;
  direction: Direction;
  session_open?: number;
  session_change_percent?: number;
}

export type PriceMap = Record<string, PriceUpdate>;

export interface Position {
  ticker: string;
  quantity: number;
  avg_cost: number;
  current_price: number;
  market_value: number;
  unrealized_pnl: number;
  unrealized_pnl_percent: number;
}

export interface Portfolio {
  cash_balance: number;
  total_value: number;
  unrealized_pnl: number;
  positions: Position[];
}

export type Side = "buy" | "sell";

export interface Trade {
  ticker: string;
  side: Side;
  quantity: number;
  price: number;
  executed_at: string;
}

export interface TradeResponse {
  trade: Trade;
  portfolio: Portfolio;
}

export interface Snapshot {
  total_value: number;
  recorded_at: string;
}

export interface WatchlistEntry {
  ticker: string;
  price: number | null;
  session_change_percent: number | null;
}

export interface TradeAction {
  ticker: string;
  side: Side;
  quantity: number;
  status: "executed" | "failed";
  price?: number;
  error?: string;
}

export interface WatchlistAction {
  ticker: string;
  action: "add" | "remove";
  status: "executed" | "failed";
  error?: string;
}

export interface ChatActions {
  trades: TradeAction[];
  watchlist_changes: WatchlistAction[];
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  actions: ChatActions | null;
  created_at?: string;
}

export interface ChatResponse {
  message: string;
  actions: ChatActions;
}

export type ConnectionStatus = "connecting" | "connected" | "reconnecting" | "disconnected";
