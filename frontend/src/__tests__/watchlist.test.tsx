import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Watchlist from "@/components/Watchlist";
import type { PriceUpdate, WatchlistEntry } from "@/lib/types";

const entries: WatchlistEntry[] = [
  { ticker: "AAPL", price: 190.5, session_change_percent: 0.2632 },
  { ticker: "PYPL", price: null, session_change_percent: null },
];

const tick = (price: number, ts: number): PriceUpdate => ({
  ticker: "AAPL", price, previous_price: 0, timestamp: ts, change: 0, change_percent: 0, direction: "flat",
  session_open: 190, session_change_percent: ((price - 190) / 190) * 100,
});

function setup(overrides: Partial<React.ComponentProps<typeof Watchlist>> = {}) {
  const props = {
    entries,
    prices: {},
    history: {},
    selected: null,
    onSelect: vi.fn(),
    onAdd: vi.fn().mockResolvedValue(undefined),
    onRemove: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  };
  const utils = render(<Watchlist {...props} />);
  return { ...utils, props };
}

describe("Watchlist", () => {
  it("renders rows, prices and a dash before the first price", () => {
    setup();
    expect(screen.getByTestId("watchlist-row-AAPL")).toBeInTheDocument();
    expect(screen.getByTestId("watchlist-price-AAPL")).toHaveTextContent("190.50");
    expect(screen.getByTestId("watchlist-change-AAPL")).toHaveTextContent("+0.26%");
    expect(screen.getByTestId("watchlist-price-PYPL")).toHaveTextContent("—");
    expect(screen.getByTestId("watchlist-change-PYPL")).toHaveTextContent("—");
  });

  it("adds an uppercased ticker and clears the input", async () => {
    const { props } = setup();
    const input = screen.getByTestId("watchlist-add-input");
    await userEvent.type(input, "nflx");
    await userEvent.click(screen.getByTestId("watchlist-add-button"));
    expect(props.onAdd).toHaveBeenCalledWith("NFLX");
    await waitFor(() => expect(input).toHaveValue(""));
  });

  it("shows the API error when an add fails", async () => {
    const onAdd = vi.fn().mockRejectedValue(new Error("Unknown ticker: APPL"));
    setup({ onAdd });
    await userEvent.type(screen.getByTestId("watchlist-add-input"), "APPL{Enter}");
    expect(await screen.findByTestId("watchlist-error")).toHaveTextContent("Unknown ticker: APPL");
  });

  it("removes a ticker", async () => {
    const { props } = setup();
    await userEvent.click(screen.getByTestId("watchlist-remove-AAPL"));
    expect(props.onRemove).toHaveBeenCalledWith("AAPL");
    expect(props.onSelect).not.toHaveBeenCalled();
  });

  it("selects a ticker on click", async () => {
    const { props } = setup();
    await userEvent.click(screen.getByTestId("watchlist-row-PYPL"));
    expect(props.onSelect).toHaveBeenCalledWith("PYPL");
  });
});

describe("price flash", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("flashes green on an uptick, red on a downtick, and clears after 500ms", () => {
    const { rerender, props } = setup({ prices: { AAPL: tick(190.5, 1) } });
    const cell = () => screen.getByTestId("watchlist-price-AAPL");
    expect(cell().className).not.toMatch(/flash-/);

    rerender(<Watchlist {...props} prices={{ AAPL: tick(191, 2) }} />);
    expect(cell()).toHaveClass("flash-up");
    expect(cell()).toHaveTextContent("191.00");

    act(() => vi.advanceTimersByTime(500));
    expect(cell().className).not.toMatch(/flash-/);

    rerender(<Watchlist {...props} prices={{ AAPL: tick(189, 3) }} />);
    expect(cell()).toHaveClass("flash-down");

    act(() => vi.advanceTimersByTime(500));
    expect(cell().className).not.toMatch(/flash-/);
  });

  it("does not flash when the price is unchanged", () => {
    const { rerender, props } = setup({ prices: { AAPL: tick(190.5, 1) } });
    rerender(<Watchlist {...props} prices={{ AAPL: tick(190.5, 2) }} />);
    expect(screen.getByTestId("watchlist-price-AAPL").className).not.toMatch(/flash-/);
  });
});
