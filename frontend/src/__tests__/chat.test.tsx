import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import ChatPanel from "@/components/ChatPanel";
import type { ChatMessage, ChatResponse } from "@/lib/types";

const history: ChatMessage[] = [
  { role: "user", content: "Buy 5 NVDA", actions: null, created_at: "2026-12-03T14:00:00Z" },
  {
    role: "assistant",
    content: "Done — bought 5 NVDA at $801.20.",
    actions: {
      trades: [
        { ticker: "NVDA", side: "buy", quantity: 5, status: "executed", price: 801.2 },
        { ticker: "TSLA", side: "buy", quantity: 100, status: "failed", error: "Insufficient cash" },
      ],
      watchlist_changes: [{ ticker: "PYPL", action: "add", status: "executed" }],
    },
    created_at: "2026-12-03T14:00:01Z",
  },
];

describe("ChatPanel", () => {
  it("restores history with inline action confirmations and failures", async () => {
    render(<ChatPanel loadHistory={() => Promise.resolve(history)} send={vi.fn()} />);
    const messages = await screen.findAllByTestId("chat-message");
    expect(messages).toHaveLength(2);
    expect(messages[0]).toHaveAttribute("data-role", "user");
    expect(messages[1]).toHaveAttribute("data-role", "assistant");

    const actions = screen.getAllByTestId("chat-action");
    expect(actions).toHaveLength(3);
    expect(actions[0]).toHaveAttribute("data-status", "executed");
    expect(actions[0]).toHaveTextContent("Bought 5 NVDA at $801.20");
    expect(actions[1]).toHaveAttribute("data-status", "failed");
    expect(actions[1]).toHaveTextContent("Insufficient cash");
    expect(actions[2]).toHaveTextContent("Added PYPL to watchlist");
  });

  it("shows a loading indicator while waiting, then the reply, and reports actions", async () => {
    let resolve!: (r: ChatResponse) => void;
    const send = vi.fn(() => new Promise<ChatResponse>((r) => (resolve = r)));
    const onActions = vi.fn();
    render(<ChatPanel loadHistory={() => Promise.resolve([])} send={send} onActions={onActions} />);

    await userEvent.type(screen.getByTestId("chat-input"), "buy one apple share");
    await userEvent.click(screen.getByTestId("chat-send"));

    expect(send).toHaveBeenCalledWith("buy one apple share");
    expect(screen.getByTestId("chat-loading")).toBeInTheDocument();
    expect(screen.getByTestId("chat-send")).toBeDisabled();
    expect(screen.getAllByTestId("chat-message")).toHaveLength(1);

    const actions = {
      trades: [{ ticker: "AAPL", side: "buy" as const, quantity: 1, status: "executed" as const, price: 190 }],
      watchlist_changes: [],
    };
    resolve({ message: "Buying 1 share of AAPL.", actions });

    await waitFor(() => expect(screen.queryByTestId("chat-loading")).not.toBeInTheDocument());
    const messages = screen.getAllByTestId("chat-message");
    expect(messages).toHaveLength(2);
    expect(messages[1]).toHaveTextContent("Buying 1 share of AAPL.");
    expect(screen.getByTestId("chat-action")).toHaveTextContent("Bought 1 AAPL at $190.00");
    expect(onActions).toHaveBeenCalledWith(actions);
  });

  it("does not report actions when the reply has none", async () => {
    const send = vi.fn().mockResolvedValue({ message: "This is a mock response from FinAlly.", actions: { trades: [], watchlist_changes: [] } });
    const onActions = vi.fn();
    render(<ChatPanel loadHistory={() => Promise.resolve([])} send={send} onActions={onActions} />);
    await userEvent.type(screen.getByTestId("chat-input"), "hello{Enter}");
    expect(await screen.findByText("This is a mock response from FinAlly.")).toBeInTheDocument();
    expect(onActions).not.toHaveBeenCalled();
  });

  it("collapses and expands", async () => {
    render(<ChatPanel loadHistory={() => Promise.resolve([])} send={vi.fn()} />);
    await userEvent.click(screen.getByTestId("chat-toggle"));
    expect(screen.getByTestId("chat-panel")).toHaveAttribute("data-open", "false");
    expect(screen.queryByTestId("chat-input")).not.toBeInTheDocument();
    await userEvent.click(screen.getByTestId("chat-toggle"));
    expect(screen.getByTestId("chat-input")).toBeInTheDocument();
  });
});
