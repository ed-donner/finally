"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { formatPrice, formatQuantity } from "@/lib/format";
import type { ChatActions, ChatMessage, ChatResponse } from "@/lib/types";

function actionLines(actions: ChatActions | null) {
  if (!actions) return [];
  const trades = (actions.trades ?? []).map((t) => {
    const verb = t.side === "buy" ? "Bought" : "Sold";
    const ok = t.status === "executed";
    return {
      ok,
      text: ok
        ? `${verb} ${formatQuantity(t.quantity)} ${t.ticker}${t.price != null ? ` at $${formatPrice(t.price)}` : ""}`
        : `Couldn't ${t.side} ${formatQuantity(t.quantity)} ${t.ticker}: ${t.error ?? "failed"}`,
    };
  });
  const watch = (actions.watchlist_changes ?? []).map((w) => {
    const ok = w.status === "executed";
    return {
      ok,
      text: ok
        ? w.action === "add"
          ? `Added ${w.ticker} to watchlist`
          : `Removed ${w.ticker} from watchlist`
        : `Couldn't ${w.action} ${w.ticker}: ${w.error ?? "failed"}`,
    };
  });
  return [...trades, ...watch];
}

export function ChatMessageView({ message }: { message: ChatMessage }) {
  const isUser = message.role === "user";
  const lines = actionLines(message.actions);
  return (
    <li data-testid="chat-message" data-role={message.role} className={`flex flex-col ${isUser ? "items-end" : "items-start"}`}>
      <div
        className={`max-w-[92%] whitespace-pre-wrap px-3 py-2 text-[13px] leading-relaxed ${
          isUser ? "bg-primary/15 text-fg" : "border-l-2 border-accent bg-raised text-fg"
        }`}
      >
        {message.content}
      </div>
      {lines.length > 0 && (
        <ul className="mt-1 flex max-w-[92%] flex-col gap-0.5">
          {lines.map((l, i) => (
            <li
              key={i}
              data-testid="chat-action"
              data-status={l.ok ? "executed" : "failed"}
              className={`num text-xs ${l.ok ? "text-up" : "text-down"}`}
            >
              {l.ok ? "✓" : "✕"} {l.text}
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

export default function ChatPanel({
  loadHistory,
  send,
  onActions,
}: {
  loadHistory: () => Promise<ChatMessage[]>;
  send: (message: string) => Promise<ChatResponse>;
  onActions?: (actions: ChatActions) => void;
}) {
  const [open, setOpen] = useState(true);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const listRef = useRef<HTMLUListElement>(null);

  useEffect(() => {
    let cancelled = false;
    loadHistory()
      .then((history) => {
        if (!cancelled) setMessages((current) => (current.length ? current : history));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [loadHistory]);

  useEffect(() => {
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages, loading, open]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const text = input.trim();
    if (!text || loading) return;
    setInput("");
    setError(null);
    setMessages((m) => [...m, { role: "user", content: text, actions: null }]);
    setLoading(true);
    try {
      const res = await send(text);
      setMessages((m) => [...m, { role: "assistant", content: res.message, actions: res.actions }]);
      const acted = (res.actions?.trades?.length ?? 0) + (res.actions?.watchlist_changes?.length ?? 0) > 0;
      if (acted) onActions?.(res.actions);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The assistant didn't respond. Try sending again.");
    } finally {
      setLoading(false);
    }
  }

  if (!open) {
    return (
      <aside className="flex w-10 shrink-0 flex-col items-center border-l border-line bg-panel py-2" data-testid="chat-panel" data-open="false">
        <button
          type="button"
          data-testid="chat-toggle"
          aria-label="Open AI assistant"
          aria-expanded={false}
          onClick={() => setOpen(true)}
          className="text-xs font-semibold text-accent [writing-mode:vertical-rl]"
        >
          Ask FinAlly
        </button>
      </aside>
    );
  }

  return (
    <aside className="flex w-[360px] shrink-0 flex-col border-l border-line bg-panel" data-testid="chat-panel" data-open="true">
      <header className="flex h-8 shrink-0 items-center justify-between border-b border-line px-3">
        <h2 className="text-[13px] font-semibold">
          FinAlly <span className="font-normal text-muted">assistant</span>
        </h2>
        <button
          type="button"
          data-testid="chat-toggle"
          aria-label="Collapse AI assistant"
          aria-expanded={true}
          onClick={() => setOpen(false)}
          className="px-1 text-muted hover:text-fg"
        >
          ›
        </button>
      </header>
      <ul ref={listRef} data-testid="chat-messages" className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-3" aria-live="polite">
        {messages.length === 0 && !loading && (
          <li className="text-xs leading-relaxed text-muted">
            Ask about your portfolio, or tell me what to do: “Buy 5 NVDA”, “How concentrated am I?”, “Add PYPL to my watchlist”.
          </li>
        )}
        {messages.map((m, i) => (
          <ChatMessageView key={i} message={m} />
        ))}
        {loading && (
          <li data-testid="chat-loading" className="flex items-center gap-1 text-xs text-muted" aria-label="FinAlly is thinking">
            <span className="thinking-dot h-1.5 w-1.5 rounded-full bg-accent" />
            <span className="thinking-dot h-1.5 w-1.5 rounded-full bg-accent" />
            <span className="thinking-dot h-1.5 w-1.5 rounded-full bg-accent" />
            <span className="ml-1">Thinking</span>
          </li>
        )}
      </ul>
      {error && (
        <p role="alert" data-testid="chat-error" className="border-t border-line px-3 py-1.5 text-xs text-down">
          {error}
        </p>
      )}
      <form onSubmit={submit} className="flex gap-2 border-t border-line p-2">
        <input
          data-testid="chat-input"
          aria-label="Message FinAlly"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask or instruct FinAlly"
          className="min-w-0 flex-1 border border-line bg-ink px-2 py-1.5 text-[13px] text-fg placeholder:text-muted/70"
        />
        <button
          type="submit"
          data-testid="chat-send"
          disabled={loading || !input.trim()}
          className="bg-secondary px-3 text-[13px] font-semibold text-white hover:brightness-110 disabled:opacity-50"
        >
          Send
        </button>
      </form>
    </aside>
  );
}
