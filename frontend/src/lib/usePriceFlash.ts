"use client";

import { useEffect, useRef, useState } from "react";

export const FLASH_MS = 500;

/** Returns "up" / "down" for FLASH_MS after the price changes, otherwise null. */
export function usePriceFlash(price: number | null | undefined): "up" | "down" | null {
  const prev = useRef(price);
  const [flash, setFlash] = useState<"up" | "down" | null>(null);

  useEffect(() => {
    const before = prev.current;
    prev.current = price;
    if (price == null || before == null || price === before) return;
    setFlash(price > before ? "up" : "down");
    const timer = setTimeout(() => setFlash(null), FLASH_MS);
    return () => clearTimeout(timer);
  }, [price]);

  return flash;
}
