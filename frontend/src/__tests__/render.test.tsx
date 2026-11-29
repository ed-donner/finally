import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { ChatBubble } from "@/components/ChatMessages";
import Header from "@/components/Header";
import PositionsTable from "@/components/PositionsTable";
import Watchlist from "@/components/Watchlist";
import type { ChatAction, Position, PriceUpdate, WatchlistEntry } from "@/lib/types";

const entry = (ticker: string, price: number | null, session_open: number | null = price): WatchlistEntry => ({
  ticker,
  price,
  previous_price: price,
  session_open,
  direction: price == null ? null : "flat",
  added_at: "2026-11-27T14:00:00.000Z",
});

const tick = (ticker: string, price: number, session_open: number): PriceUpdate => ({
  ticker,
  price,
  previous_price: price,
  session_open,
  timestamp: 1,
  change: 0,
  change_percent: 0,
  direction: "flat",
});

describe("Watchlist", () => {
  const props = {
    history: {},
    selected: "AAPL",
    onSelect: vi.fn(),
    onAdd: vi.fn(async () => null),
    onRemove: vi.fn(),
  };

  it("renders rows with live prices, daily % and — for unpriced", () => {
    render(
      <Watchlist
        {...props}
        entries={[entry("AAPL", 190, 190), entry("PYPL", null, null)]}
        prices={{ AAPL: tick("AAPL", 199.5, 190) }}
      />,
    );
    expect(screen.getByTestId("watchlist")).toBeInTheDocument();
    expect(screen.getByTestId("watchlist-price-AAPL")).toHaveTextContent("199.50");
    expect(within(screen.getByTestId("watchlist-row-AAPL")).getByText("+5.00%")).toBeInTheDocument();
    expect(screen.getByTestId("watchlist-price-PYPL")).toHaveTextContent("—");
  });

  it("flashes on price change", () => {
    const { rerender } = render(<Watchlist {...props} entries={[entry("AAPL", 190)]} prices={{}} />);
    rerender(<Watchlist {...props} entries={[entry("AAPL", 190)]} prices={{ AAPL: tick("AAPL", 191, 190) }} />);
    expect(screen.getByTestId("watchlist-price-AAPL")).toHaveClass("flash-up");
    rerender(<Watchlist {...props} entries={[entry("AAPL", 190)]} prices={{ AAPL: tick("AAPL", 189, 190) }} />);
    expect(screen.getByTestId("watchlist-price-AAPL")).toHaveClass("flash-down");
    expect(screen.getByTestId("watchlist-price-AAPL")).not.toHaveClass("flash-up");
  });

  it("remove and add invoke callbacks", async () => {
    const onRemove = vi.fn();
    const onAdd = vi.fn(async () => "Watchlist is full");
    render(<Watchlist {...props} onRemove={onRemove} onAdd={onAdd} entries={[entry("AAPL", 190)]} prices={{}} />);
    fireEvent.click(screen.getByTestId("watchlist-remove-AAPL"));
    expect(onRemove).toHaveBeenCalledWith("AAPL");
    fireEvent.change(screen.getByTestId("watchlist-add-input"), { target: { value: "pypl" } });
    await act(async () => {
      fireEvent.click(screen.getByTestId("watchlist-add-button"));
    });
    expect(onAdd).toHaveBeenCalledWith("PYPL");
    expect(await screen.findByText("Watchlist is full")).toBeInTheDocument();
  });
});

describe("PositionsTable", () => {
  const pos: Position[] = [
    { ticker: "AAPL", quantity: 10, avg_cost: 190.5, current_price: 191.24, market_value: 1912.4, unrealized_pnl: 7.4, unrealized_pnl_percent: 0.39, weight: 0.1911 },
    { ticker: "TSLA", quantity: 2.5, avg_cost: 250, current_price: 240, market_value: 600, unrealized_pnl: -25, unrealized_pnl_percent: -4, weight: 0.06 },
  ];
  it("renders a row per position with P&L", () => {
    render(<PositionsTable positions={pos} />);
    const row = screen.getByTestId("position-row-AAPL");
    expect(row).toHaveTextContent("190.50");
    expect(row).toHaveTextContent("191.24");
    expect(row).toHaveTextContent("+$7.40");
    expect(row).toHaveTextContent("+0.39%");
    const tsla = screen.getByTestId("position-row-TSLA");
    expect(tsla).toHaveTextContent("-$25.00");
    expect(tsla).toHaveTextContent("2.5");
  });
  it("shows empty state", () => {
    render(<PositionsTable positions={[]} />);
    expect(screen.getByTestId("positions-table")).toHaveTextContent("No open positions");
  });
});

describe("Chat messages", () => {
  const actions: ChatAction[] = [
    { type: "watchlist", ticker: "PYPL", action: "add", status: "executed", error: null },
    { type: "trade", ticker: "NVDA", side: "buy", quantity: 5, price: 875.2, status: "executed", error: null },
    { type: "trade", ticker: "TSLA", side: "sell", quantity: 100, price: null, status: "failed", error: "Insufficient shares: hold 0, tried to sell 100" },
  ];
  it("renders assistant message with nested executed and failed actions", () => {
    render(<ChatBubble message={{ role: "assistant", content: "Placing orders.", actions }} />);
    const msg = screen.getByTestId("chat-message");
    expect(msg).toHaveAttribute("data-role", "assistant");
    expect(msg).toHaveTextContent("Placing orders.");
    const chips = within(msg).getAllByTestId("chat-action");
    expect(chips).toHaveLength(3);
    expect(chips.map((c) => c.getAttribute("data-status"))).toEqual(["executed", "executed", "failed"]);
    expect(chips[1]).toHaveTextContent("BUY 5 NVDA @ 875.20");
    expect(chips[2]).toHaveTextContent("Insufficient shares: hold 0, tried to sell 100");
  });
  it("renders user message without actions", () => {
    render(<ChatBubble message={{ role: "user", content: "Buy 5 NVDA", actions: null }} />);
    expect(screen.getByTestId("chat-message")).toHaveAttribute("data-role", "user");
    expect(screen.queryByTestId("chat-action")).toBeNull();
  });
});

describe("Header", () => {
  it("shows totals and connection status", () => {
    render(<Header totalValue={10007.4} cash={8095} unrealizedPnl={7.4} status="reconnecting" />);
    expect(screen.getByTestId("header-total-value")).toHaveTextContent("$10,007.40");
    expect(screen.getByTestId("header-cash")).toHaveTextContent("$8,095.00");
    expect(screen.getByTestId("connection-status")).toHaveAttribute("data-status", "reconnecting");
  });
});
