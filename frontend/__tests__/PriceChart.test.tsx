import { render, screen } from "@testing-library/react";
import PriceChart from "@/components/PriceChart";

const setData = jest.fn();
const update = jest.fn();
const remove = jest.fn();
const createChart = jest.fn(() => ({
  addSeries: () => ({ setData, update }),
  applyOptions: jest.fn(),
  timeScale: () => ({ fitContent: jest.fn() }),
  remove,
}));

// virtual: the package only ships ES modules, which Jest cannot resolve here
jest.mock(
  "lightweight-charts",
  () => ({ createChart: () => createChart(), LineSeries: {} }),
  { virtual: true },
);

beforeAll(() => {
  global.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});

beforeEach(() => jest.clearAllMocks());

const histories: Record<string, number[]> = { AAPL: [190, 191], NVDA: [800, 801, 802] };
const getHistory = (ticker: string) => histories[ticker] ?? [];

describe("PriceChart", () => {
  it("shows a placeholder and no chart without a ticker", () => {
    render(<PriceChart ticker={null} getHistory={getHistory} />);
    expect(screen.getByText(/Select a ticker/)).toBeInTheDocument();
    expect(createChart).not.toHaveBeenCalled();
  });

  // The watchlist loads after the first render, so ticker always starts as null
  it("creates the chart when the ticker arrives after the first render", () => {
    const { rerender } = render(<PriceChart ticker={null} getHistory={getHistory} />);
    rerender(<PriceChart ticker="AAPL" getHistory={getHistory} />);
    expect(createChart).toHaveBeenCalledTimes(1);
    expect(setData.mock.calls[0][0].map((d: { value: number }) => d.value)).toEqual([190, 191]);
  });

  it("reuses the chart and swaps the data when the ticker changes", () => {
    const { rerender } = render(<PriceChart ticker="AAPL" getHistory={getHistory} />);
    rerender(<PriceChart ticker="NVDA" getHistory={getHistory} />);
    expect(createChart).toHaveBeenCalledTimes(1);
    expect(remove).not.toHaveBeenCalled();
    expect(setData.mock.lastCall![0].map((d: { value: number }) => d.value)).toEqual([800, 801, 802]);
  });
});
