import { fmtPrice, fmtQty } from "@/lib/format";
import type { ChatAction, ChatMessage } from "@/lib/types";

export function describeAction(a: ChatAction): string {
  if (a.type === "trade") {
    const verb = a.side === "buy" ? "BUY" : "SELL";
    const at = a.price != null ? ` @ ${fmtPrice(a.price)}` : "";
    return `${verb} ${fmtQty(a.quantity)} ${a.ticker}${at}`;
  }
  return `${a.action === "add" ? "WATCH +" : "WATCH −"} ${a.ticker}`;
}

export function ActionChip({ action }: { action: ChatAction }) {
  const ok = action.status === "executed";
  return (
    <div
      data-testid="chat-action"
      data-status={action.status}
      className={`flex flex-col gap-0.5 border-l-2 px-2 py-1 font-mono text-[10.5px] rounded-r-[2px] ${
        ok ? "border-up bg-up/10 text-up" : "border-down bg-down/10 text-down"
      }`}
    >
      <span className="flex items-center gap-1.5">
        <span>{ok ? "✓" : "✕"}</span>
        <span className="font-semibold">{describeAction(action)}</span>
        <span className="ml-auto text-[9px] uppercase tracking-[0.14em] opacity-80">{action.status}</span>
      </span>
      {!ok && action.error && <span className="text-[10px] text-down/90">{action.error}</span>}
    </div>
  );
}

export function ChatBubble({ message }: { message: Pick<ChatMessage, "role" | "content" | "actions"> }) {
  const isUser = message.role === "user";
  return (
    <div
      data-testid="chat-message"
      data-role={message.role}
      className={`flex flex-col gap-1.5 ${isUser ? "items-end" : "items-start"}`}
    >
      <span className="text-[9px] font-mono uppercase tracking-[0.16em] text-mute-dim">
        {isUser ? "You" : <span className="text-accent-yellow">FinAlly</span>}
      </span>
      <div
        className={`max-w-[92%] whitespace-pre-wrap text-[12.5px] leading-relaxed px-2.5 py-1.5 rounded-[3px] ${
          isUser ? "bg-accent-blue/15 border border-accent-blue/30 text-mute-bright" : "bg-ink-800 border border-ink-700 text-mute-bright"
        }`}
      >
        {message.content}
      </div>
      {message.actions && message.actions.length > 0 && (
        <div className="flex flex-col gap-1 w-[92%]">
          {message.actions.map((a, i) => (
            <ActionChip key={i} action={a} />
          ))}
        </div>
      )}
    </div>
  );
}
