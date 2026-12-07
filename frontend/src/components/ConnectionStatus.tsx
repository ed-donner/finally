import type { ConnectionStatus as Status } from "@/lib/types";

const LABELS: Record<Status, string> = {
  connecting: "Connecting",
  connected: "Live",
  reconnecting: "Reconnecting",
  disconnected: "Disconnected",
};

const DOT: Record<Status, string> = {
  connecting: "bg-accent status-pulse",
  connected: "bg-up",
  reconnecting: "bg-accent status-pulse",
  disconnected: "bg-down",
};

export default function ConnectionStatus({ status }: { status: Status }) {
  return (
    <div
      data-testid="connection-status"
      data-status={status}
      role="status"
      aria-label={`Price stream: ${LABELS[status]}`}
      className="flex items-center gap-2 text-xs text-muted"
    >
      <span className={`inline-block h-2 w-2 rounded-full ${DOT[status]}`} />
      <span>{LABELS[status]}</span>
    </div>
  );
}
