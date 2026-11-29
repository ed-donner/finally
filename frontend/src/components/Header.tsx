import { STATUS_LABEL } from "@/lib/connection";
import { fmtMoney, fmtSignedMoney, signClass } from "@/lib/format";
import type { ConnectionStatus } from "@/lib/types";

const DOT: Record<ConnectionStatus, string> = {
  connected: "bg-up text-up/60 dot-live",
  reconnecting: "bg-accent-yellow text-accent-yellow/60",
  disconnected: "bg-down text-down/60",
};

interface Props {
  totalValue: number | null;
  cash: number | null;
  unrealizedPnl: number | null;
  status: ConnectionStatus;
}

function Stat({ label, children, testId }: { label: string; children: React.ReactNode; testId?: string }) {
  return (
    <div className="flex flex-col justify-center px-4 border-l border-ink-700 h-full">
      <span className="text-[9px] font-mono uppercase tracking-[0.18em] text-mute-dim">{label}</span>
      <span data-testid={testId} className="font-mono text-[15px] font-semibold leading-tight">
        {children}
      </span>
    </div>
  );
}

export default function Header({ totalValue, cash, unrealizedPnl, status }: Props) {
  return (
    <header className="h-12 shrink-0 flex items-stretch border-b border-ink-700 bg-ink-900/95 backdrop-blur">
      <div className="flex items-center gap-3 px-4">
        <div className="flex items-baseline font-mono">
          <span className="text-[17px] font-bold tracking-tight text-mute-bright">Fin</span>
          <span className="text-[17px] font-bold tracking-tight text-accent-yellow">Ally</span>
        </div>
        <span className="hidden md:inline text-[9px] font-mono uppercase tracking-[0.2em] text-mute-dim border border-ink-600 px-1.5 py-0.5 rounded-[2px]">
          AI Trading Workstation
        </span>
      </div>
      <div className="flex-1" />
      <Stat label="Portfolio Value" testId="header-total-value">
        <span className="text-mute-bright">{fmtMoney(totalValue)}</span>
      </Stat>
      <Stat label="Unrealized P&L">
        <span className={signClass(unrealizedPnl)}>{fmtSignedMoney(unrealizedPnl)}</span>
      </Stat>
      <Stat label="Cash" testId="header-cash">
        <span className="text-accent-blue">{fmtMoney(cash)}</span>
      </Stat>
      <div className="flex items-center gap-2 px-4 border-l border-ink-700">
        <span
          data-testid="connection-status"
          data-status={status}
          title={`Price stream: ${status}`}
          className={`inline-block w-2 h-2 rounded-full ${DOT[status]}`}
        />
        <span className="text-[10px] font-mono tracking-[0.16em] text-mute">{STATUS_LABEL[status]}</span>
      </div>
    </header>
  );
}
