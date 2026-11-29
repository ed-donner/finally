import type { ConnectionStatus } from "./types";

// EventSource.readyState values (inlined so this module is usable without a DOM).
export const ES_CONNECTING = 0;
export const ES_OPEN = 1;
export const ES_CLOSED = 2;

export type ConnectionEvent = "open" | "error";

/**
 * Connection status state machine (PLAN §10):
 * onopen → connected; onerror with CONNECTING → reconnecting; CLOSED → disconnected.
 */
export function nextConnectionStatus(
  current: ConnectionStatus,
  event: ConnectionEvent,
  readyState: number,
): ConnectionStatus {
  if (event === "open") return "connected";
  if (readyState === ES_CLOSED) return "disconnected";
  if (readyState === ES_CONNECTING) return "reconnecting";
  return current;
}

export const STATUS_LABEL: Record<ConnectionStatus, string> = {
  connected: "LIVE",
  reconnecting: "RECONNECTING",
  disconnected: "OFFLINE",
};
