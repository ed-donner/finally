import { ES_CLOSED, ES_CONNECTING, ES_OPEN, nextConnectionStatus } from "@/lib/connection";
import { flashClass, priceDirection } from "@/lib/flash";

describe("price flash", () => {
  it("maps direction to class", () => {
    expect(flashClass("up")).toBe("flash-up");
    expect(flashClass("down")).toBe("flash-down");
    expect(flashClass("flat")).toBe("");
    expect(flashClass(null)).toBe("");
  });
  it("derives direction from consecutive prices", () => {
    expect(priceDirection(100, 101)).toBe("up");
    expect(priceDirection(100, 99)).toBe("down");
    expect(priceDirection(100, 100)).toBe("flat");
    expect(priceDirection(undefined, 100)).toBe("flat");
    expect(priceDirection(100, null)).toBe("flat");
  });
});

describe("connection status", () => {
  it("open → connected", () => {
    expect(nextConnectionStatus("reconnecting", "open", ES_OPEN)).toBe("connected");
    expect(nextConnectionStatus("disconnected", "open", ES_OPEN)).toBe("connected");
  });
  it("error while CONNECTING → reconnecting", () => {
    expect(nextConnectionStatus("connected", "error", ES_CONNECTING)).toBe("reconnecting");
  });
  it("error when CLOSED → disconnected", () => {
    expect(nextConnectionStatus("connected", "error", ES_CLOSED)).toBe("disconnected");
    expect(nextConnectionStatus("reconnecting", "error", ES_CLOSED)).toBe("disconnected");
  });
  it("full cycle", () => {
    let s = nextConnectionStatus("reconnecting", "open", ES_OPEN);
    s = nextConnectionStatus(s, "error", ES_CONNECTING);
    expect(s).toBe("reconnecting");
    s = nextConnectionStatus(s, "open", ES_OPEN);
    expect(s).toBe("connected");
  });
});
