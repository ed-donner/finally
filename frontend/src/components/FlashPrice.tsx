"use client";

import { useEffect, useRef } from "react";
import { FLASH_MS, flashClass, priceDirection } from "@/lib/flash";
import { fmtPrice } from "@/lib/format";

interface Props {
  price: number | null | undefined;
  className?: string;
  testId?: string;
}

/** A price cell that briefly flashes green/red when its value changes. */
export default function FlashPrice({ price, className = "", testId }: Props) {
  const ref = useRef<HTMLSpanElement>(null);
  const prev = useRef<number | null | undefined>(price);

  useEffect(() => {
    const el = ref.current;
    const dir = priceDirection(prev.current, price);
    prev.current = price;
    const cls = flashClass(dir);
    if (!el || !cls) return;
    el.classList.remove("flash-up", "flash-down");
    void el.offsetWidth; // restart animation
    el.classList.add(cls);
    const t = setTimeout(() => el.classList.remove(cls), FLASH_MS);
    return () => clearTimeout(t);
  }, [price]);

  return (
    <span ref={ref} data-testid={testId} className={`rounded-[2px] px-1 -mx-1 ${className}`}>
      {fmtPrice(price)}
    </span>
  );
}
