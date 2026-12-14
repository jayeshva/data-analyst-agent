import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronLeft, ChevronRight, ChevronUp } from "lucide-react";
import type { Cell, Frame } from "../api";
import { fmtCell } from "../format";

type Edges = { up: boolean; down: boolean; left: boolean; right: boolean };
const NONE: Edges = { up: false, down: false, left: false, right: false };

/** Which directions the table can still scroll in. */
function edgesOf(el: HTMLElement): Edges {
  const slack = 2;
  return {
    up: el.scrollTop > slack,
    down: el.scrollTop + el.clientHeight < el.scrollHeight - slack,
    left: el.scrollLeft > slack,
    right: el.scrollLeft + el.clientWidth < el.scrollWidth - slack,
  };
}

export function DataTable({ frame, maxHeight = 280, total }: { frame: Frame; maxHeight?: number; total?: number }) {
  const box = useRef<HTMLDivElement>(null);
  const [edges, setEdges] = useState<Edges>(NONE);

  const measure = useCallback(() => {
    if (box.current) setEdges(edgesOf(box.current));
  }, []);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    if (el.firstElementChild) ro.observe(el.firstElementChild);
    return () => ro.disconnect();
  }, [measure, frame]);

  const scroll = (dx: number, dy: number) => {
    const el = box.current;
    if (!el) return;
    el.scrollBy({ left: dx * el.clientWidth * 0.75, top: dy * el.clientHeight * 0.75, behavior: "smooth" });
  };

  if (!frame.rows.length) return <div className="rounded-lg bg-wash px-3 py-2 text-xs text-ink-faint">No rows returned.</div>;
  const numeric = frame.columns.map((_, i) => frame.rows.every((r) => r[i] === null || typeof r[i] === "number"));
  const scrollable = edges.up || edges.down || edges.left || edges.right;
  const more = total !== undefined && total > frame.rows.length;

  return (
    <div className="w-full min-w-0 max-w-full overflow-hidden rounded-lg border border-line">
      <div className="relative">
        <div ref={box} onScroll={measure} className="scrollbar-soft overflow-auto overscroll-contain" style={{ maxHeight }}>
          <table className="w-max min-w-full border-collapse text-xs">
            <thead className="sticky top-0 z-10 bg-wash">
              <tr>
                {frame.columns.map((c, i) => (
                  <th key={i} className={`whitespace-nowrap px-3 py-2 font-medium text-ink-soft ${numeric[i] ? "text-right" : "text-left"}`}>
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {frame.rows.map((row, r) => (
                <tr key={r} className="border-t border-line/70 odd:bg-surface even:bg-paper/40 hover:bg-moss-50">
                  {row.map((v: Cell, i) => (
                    <td
                      key={i}
                      className={`whitespace-nowrap px-3 py-1.5 ${numeric[i] ? "text-right font-mono tabular text-ink" : "text-ink-soft"} ${v === null ? "text-ink-faint" : ""}`}
                    >
                      {fmtCell(v)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {/* fade at the edges that hide more columns */}
        {edges.left && <div className="pointer-events-none absolute inset-y-0 left-0 w-6 bg-gradient-to-r from-surface to-transparent" />}
        {edges.right && <div className="pointer-events-none absolute inset-y-0 right-0 w-6 bg-gradient-to-l from-surface to-transparent" />}
      </div>

      {(scrollable || more) && (
        <div className="flex items-center gap-2 border-t border-line bg-wash/60 px-2 py-1 text-[11px] text-ink-faint">
          <span className="flex-1 px-1">
            {frame.rows.length.toLocaleString()} rows × {frame.columns.length} columns
            {more && ` · showing ${frame.rows.length.toLocaleString()} of ${total!.toLocaleString()}`}
          </span>
          {scrollable && (
            <div className="flex items-center gap-0.5" role="group" aria-label="Scroll table">
              <ScrollButton label="Scroll left" disabled={!edges.left} onClick={() => scroll(-1, 0)} icon={ChevronLeft} />
              <ScrollButton label="Scroll up" disabled={!edges.up} onClick={() => scroll(0, -1)} icon={ChevronUp} />
              <ScrollButton label="Scroll down" disabled={!edges.down} onClick={() => scroll(0, 1)} icon={ChevronDown} />
              <ScrollButton label="Scroll right" disabled={!edges.right} onClick={() => scroll(1, 0)} icon={ChevronRight} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function ScrollButton({ label, disabled, onClick, icon: Icon }: { label: string; disabled: boolean; onClick: () => void; icon: typeof ChevronLeft }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={label}
      className="rounded-md p-1 text-ink-soft transition hover:bg-surface hover:text-ink disabled:opacity-30 disabled:hover:bg-transparent"
    >
      <Icon className="h-3.5 w-3.5" />
    </button>
  );
}
