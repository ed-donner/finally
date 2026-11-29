"use client";

import { useEffect, useRef, useState } from "react";
import { ChatBubble } from "./ChatMessages";
import { api } from "@/lib/api";
import type { ChatAction, ChatMessage } from "@/lib/types";

type Msg = Pick<ChatMessage, "role" | "content" | "actions"> & { id: string };

interface Props {
  open: boolean;
  onToggle: () => void;
  onActions: (actions: ChatAction[]) => void;
}

const SUGGESTIONS = ["How is my portfolio doing?", "Buy 5 NVDA", "Add PYPL to my watchlist"];

export default function ChatPanel({ open, onToggle, onActions }: Props) {
  const [messages, setMessages] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api
      .chatHistory()
      .then((m) => setMessages(m))
      .catch(() => {});
  }, []);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [messages, loading, open]);

  const send = async (text: string) => {
    const msg = text.trim();
    if (!msg || loading) return;
    setInput("");
    setMessages((m) => [...m, { id: `local-${Date.now()}`, role: "user", content: msg, actions: null }]);
    setLoading(true);
    try {
      const res = await api.chat(msg);
      setMessages((m) => [
        ...m,
        { id: `local-${Date.now()}-a`, role: "assistant", content: res.message, actions: res.actions ?? [] },
      ]);
      onActions(res.actions ?? []);
    } catch (e) {
      setMessages((m) => [
        ...m,
        {
          id: `local-${Date.now()}-e`,
          role: "assistant",
          content: `Sorry — I couldn't reach the assistant (${e instanceof Error ? e.message : "network error"}).`,
          actions: [],
        },
      ]);
    } finally {
      setLoading(false);
    }
  };

  return (
    <aside
      data-testid="chat-panel"
      data-open={open}
      className={`panel h-full transition-[width] duration-200 ${open ? "w-full lg:w-[360px]" : "w-full lg:w-10"}`}
    >
      {open ? (
        <>
          <div className="panel-title">
            <span className="flex items-center gap-2">
              <span className="tag">◆</span> AI Copilot
              <span className="normal-case tracking-normal text-mute-dim">gpt-oss-120b · cerebras</span>
            </span>
            <button type="button" onClick={onToggle} aria-label="Collapse chat" className="text-mute hover:text-mute-bright">
              ⟩
            </button>
          </div>
          <div ref={scroller} className="flex-1 min-h-0 overflow-y-auto px-3 py-3 flex flex-col gap-3">
            {messages.length === 0 && !loading && (
              <div className="flex flex-col gap-2 mt-2">
                <p className="text-[12px] text-mute leading-relaxed">
                  I&apos;m <span className="text-accent-yellow">FinAlly</span>, your trading copilot. Ask me to analyze your
                  portfolio, place orders, or manage your watchlist.
                </p>
                {SUGGESTIONS.map((s) => (
                  <button
                    key={s}
                    type="button"
                    onClick={() => send(s)}
                    className="text-left font-mono text-[11px] text-accent-blue border border-ink-600 hover:border-accent-blue rounded-[2px] px-2 py-1.5 transition-colors"
                  >
                    › {s}
                  </button>
                ))}
              </div>
            )}
            {messages.map((m) => (
              <ChatBubble key={m.id} message={m} />
            ))}
            {loading && (
              <div data-testid="chat-loading" className="flex items-center gap-2 font-mono text-[11px] text-mute">
                <span className="text-accent-yellow">FinAlly</span>
                <span className="typing text-accent-yellow text-[16px] leading-none">
                  <span>●</span>
                  <span>●</span>
                  <span>●</span>
                </span>
              </div>
            )}
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              send(input);
            }}
            className="p-2 border-t border-ink-700 flex gap-1.5"
          >
            <input
              data-testid="chat-input"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask FinAlly…"
              className="input flex-1 min-w-0 font-sans text-[12.5px]"
            />
            <button data-testid="chat-send" type="submit" disabled={loading || !input.trim()} className="btn btn-purple">
              Send
            </button>
          </form>
        </>
      ) : (
        <button
          type="button"
          onClick={onToggle}
          aria-label="Open chat"
          className="flex-1 flex lg:flex-col items-center justify-center gap-3 py-3 text-mute hover:text-accent-yellow"
        >
          <span>⟨</span>
          <span className="font-mono text-[10px] tracking-[0.2em] lg:[writing-mode:vertical-rl]">AI COPILOT</span>
        </button>
      )}
    </aside>
  );
}
