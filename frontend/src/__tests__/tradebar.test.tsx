import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import TradeBar from "@/components/TradeBar";
import PositionsTable from "@/components/PositionsTable";
import { ApiError } from "@/lib/api";

describe("TradeBar", () => {
  it("submits buys and sells and shows the fill", async () => {
    const onTrade = vi.fn().mockResolvedValue({ ticker: "AAPL", side: "buy", quantity: 3, price: 190.5, executed_at: "" });
    render(<TradeBar defaultTicker="AAPL" livePrice={() => 190.5} onTrade={onTrade} />);
    const qty = screen.getByTestId("trade-quantity");
    await userEvent.clear(qty);
    await userEvent.type(qty, "3");
    await userEvent.click(screen.getByTestId("trade-buy"));
    expect(onTrade).toHaveBeenCalledWith("AAPL", "buy", 3);
    expect(await screen.findByTestId("trade-success")).toHaveTextContent("Bought 3 AAPL at $190.50");

    await userEvent.click(screen.getByTestId("trade-sell"));
    expect(onTrade).toHaveBeenLastCalledWith("AAPL", "sell", 3);
  });

  it("shows the 400 detail from the API", async () => {
    const onTrade = vi.fn().mockRejectedValue(new ApiError("Insufficient cash", 400));
    render(<TradeBar defaultTicker="AAPL" livePrice={() => undefined} onTrade={onTrade} />);
    await userEvent.click(screen.getByTestId("trade-buy"));
    expect(await screen.findByTestId("trade-error")).toHaveTextContent("Insufficient cash");
  });

  it("rejects an invalid quantity without calling the API", async () => {
    const onTrade = vi.fn();
    render(<TradeBar defaultTicker="AAPL" livePrice={() => undefined} onTrade={onTrade} />);
    await userEvent.clear(screen.getByTestId("trade-quantity"));
    await userEvent.click(screen.getByTestId("trade-sell"));
    expect(onTrade).not.toHaveBeenCalled();
    expect(screen.getByTestId("trade-error")).toBeInTheDocument();
  });
});

describe("PositionsTable", () => {
  it("renders one row per position with P&L", () => {
    render(
      <PositionsTable
        onSelect={vi.fn()}
        positions={[
          { ticker: "AAPL", quantity: 10, avg_cost: 190.5, current_price: 193.05, market_value: 1930.5, unrealized_pnl: 25.5, unrealized_pnl_percent: 1.3386 },
        ]}
      />,
    );
    const row = screen.getByTestId("position-row-AAPL");
    expect(row).toHaveTextContent("$1,930.50");
    expect(row).toHaveTextContent("+$25.50");
    expect(row).toHaveTextContent("+1.34%");
  });

  it("shows an empty state", () => {
    render(<PositionsTable positions={[]} onSelect={vi.fn()} />);
    expect(screen.getByTestId("positions-empty")).toBeInTheDocument();
  });
});
