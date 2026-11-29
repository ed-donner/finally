import type { Direction } from "./types";

/** Direction of a price move between two observed prices. */
export function priceDirection(prev: number | null | undefined, next: number | null | undefined): Direction {
  if (prev == null || next == null) return "flat";
  if (next > prev) return "up";
  if (next < prev) return "down";
  return "flat";
}

/** CSS class applied briefly to flash a price cell. Flat moves don't flash. */
export function flashClass(direction: Direction | null | undefined): string {
  if (direction === "up") return "flash-up";
  if (direction === "down") return "flash-down";
  return "";
}

export const FLASH_MS = 500;
