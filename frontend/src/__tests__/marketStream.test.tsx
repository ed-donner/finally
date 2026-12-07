import { act, render, screen } from "@testing-library/react";
import ConnectionStatus from "@/components/ConnectionStatus";
import { appendHistory, useMarketStream } from "@/lib/marketStream";
import type { PriceUpdate } from "@/lib/types";

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  readyState = 0;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onmessage: ((e: MessageEvent<string>) => void) | null = null;
  closed = false;
  constructor(public url: string) {
    FakeEventSource.instances.push(this);
  }
  close() {
    this.closed = true;
    this.readyState = 2;
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
  fail(readyState: number) {
    this.readyState = readyState;
    this.onerror?.();
  }
  send(data: unknown) {
    this.onmessage?.({ data: JSON.stringify(data) } as MessageEvent<string>);
  }
}

function Probe() {
  const { status, prices, history } = useMarketStream();
  return (
    <div>
      <ConnectionStatus status={status} />
      <span data-testid="aapl">{prices.AAPL?.price ?? "none"}</span>
      <span data-testid="points">{history.AAPL?.length ?? 0}</span>
    </div>
  );
}

const tick = (price: number, timestamp: number): PriceUpdate => ({
  ticker: "AAPL", price, previous_price: price, timestamp, change: 0, change_percent: 0, direction: "flat",
});

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

describe("connection status", () => {
  it("transitions connecting → connected → reconnecting → connected → disconnected", () => {
    const { unmount } = render(<Probe />);
    const status = () => screen.getByTestId("connection-status").getAttribute("data-status");
    const es = FakeEventSource.instances[0];
    expect(es.url).toBe("/api/stream/prices");
    expect(status()).toBe("connecting");

    act(() => es.open());
    expect(status()).toBe("connected");

    act(() => es.fail(0)); // browser retrying
    expect(status()).toBe("reconnecting");

    act(() => es.open());
    expect(status()).toBe("connected");

    act(() => es.fail(2)); // gave up
    expect(status()).toBe("disconnected");

    unmount();
    expect(es.closed).toBe(true);
  });

  it("stores streamed prices and accumulates history", () => {
    render(<Probe />);
    const es = FakeEventSource.instances[0];
    act(() => es.send({ AAPL: tick(190, 1000.1) }));
    act(() => es.send({ AAPL: tick(191, 1001.2) }));
    expect(screen.getByTestId("aapl")).toHaveTextContent("191");
    expect(screen.getByTestId("points")).toHaveTextContent("2");
  });
});

describe("appendHistory", () => {
  it("skips unchanged ticks and merges ticks within the same second", () => {
    let h = appendHistory({}, {}, { AAPL: tick(190, 1000.1) });
    const same = appendHistory(h, { AAPL: tick(190, 1000.1) }, { AAPL: tick(190, 1000.1) });
    expect(same).toBe(h);
    h = appendHistory(h, { AAPL: tick(190, 1000.1) }, { AAPL: tick(190.5, 1000.6) });
    expect(h.AAPL).toEqual([{ time: 1000, value: 190.5 }]);
    h = appendHistory(h, { AAPL: tick(190.5, 1000.6) }, { AAPL: tick(191, 1001.1) });
    expect(h.AAPL).toEqual([
      { time: 1000, value: 190.5 },
      { time: 1001, value: 191 },
    ]);
  });
});
