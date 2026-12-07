import type { ReactNode } from "react";

export default function Panel({
  title,
  aside,
  children,
  className = "",
  bodyClassName = "",
  testId,
  dataTicker,
}: {
  title: ReactNode;
  aside?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
  testId?: string;
  dataTicker?: string;
}) {
  return (
    <section data-testid={testId} data-ticker={dataTicker} className={`flex min-h-0 min-w-0 flex-col border border-line bg-panel ${className}`}>
      <header className="flex h-8 shrink-0 items-center justify-between gap-2 border-b border-line px-3">
        <h2 className="text-[13px] font-semibold text-fg">{title}</h2>
        {aside && <div className="flex items-center gap-2 text-xs text-muted">{aside}</div>}
      </header>
      <div className={`min-h-0 flex-1 ${bodyClassName}`}>{children}</div>
    </section>
  );
}
