import React, { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

const OPEN_DELAY_MS = 120;
const CLOSE_DELAY_MS = 200;
const GUTTER = 8;

export interface BreakdownRow {
  label: React.ReactNode;
  value: React.ReactNode;
  /** Visual tone for the value column. */
  tone?: "pos" | "neg" | "muted" | "total";
  /** Indented sub-row (e.g. a discount under repair). */
  sub?: boolean;
}

/** Table body for a hover breakdown: label … value rows with an optional bold total row. */
export function BreakdownTable({ title, rows, note }: { title: string; rows: BreakdownRow[]; note?: string }) {
  return (
    <div className="min-w-[220px] max-w-[300px]">
      <div className="text-[11px] font-semibold text-[var(--text-primary)] mb-1.5">{title}</div>
      <div className="space-y-0.5">
        {rows.map((r, i) => (
          <div
            key={i}
            className={`flex items-baseline justify-between gap-4 text-[11.5px] ${
              r.tone === "total" ? "border-t border-[var(--border-color)] mt-1 pt-1 font-semibold" : ""
            } ${r.sub ? "pl-3 text-[var(--text-muted)]" : ""}`}
          >
            <span className={r.tone === "total" ? "text-[var(--text-primary)]" : "text-[var(--text-secondary)]"}>
              {r.label}
            </span>
            <span
              className="num whitespace-nowrap"
              style={{
                color:
                  r.tone === "pos"
                    ? "var(--success)"
                    : r.tone === "neg"
                      ? "var(--danger)"
                      : r.tone === "muted"
                        ? "var(--text-muted)"
                        : "var(--text-primary)",
              }}
            >
              {r.value}
            </span>
          </div>
        ))}
      </div>
      {note && <div className="mt-1.5 text-[10.5px] text-[var(--text-muted)]">{note}</div>}
    </div>
  );
}

/**
 * Inline trigger that reveals a breakdown popover on hover, focus or tap.
 *
 * The popover is portalled to `document.body` with fixed positioning so it is never clipped by
 * `overflow-hidden` cards, truncating cells or scrolling panes. Key and click events are stopped
 * here so the surrounding clickable card never treats them as its own.
 */
export function StatHover({
  children,
  content,
  ariaLabel,
  testId,
}: {
  children: React.ReactNode;
  content: React.ReactNode;
  ariaLabel: string;
  testId?: string;
}) {
  const [open, setOpen] = useState(false);
  const [pinned, setPinned] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const popRef = useRef<HTMLDivElement>(null);
  const timerRef = useRef<number | null>(null);
  const id = useId();

  const clearTimer = () => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  };
  const schedule = (next: boolean, delay: number) => {
    clearTimer();
    timerRef.current = window.setTimeout(() => {
      timerRef.current = null;
      setOpen(next);
      if (!next) setPinned(false);
    }, delay);
  };
  const close = useCallback(() => {
    clearTimer();
    setOpen(false);
    setPinned(false);
  }, []);

  useEffect(() => () => clearTimer(), []);

  const place = useCallback(() => {
    const t = triggerRef.current;
    const p = popRef.current;
    if (!t || !p) return;
    const r = t.getBoundingClientRect();
    const pw = p.offsetWidth;
    const ph = p.offsetHeight;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let top = r.bottom + 6;
    if (top + ph > vh - GUTTER && r.top - 6 - ph >= GUTTER) top = r.top - 6 - ph;
    top = Math.max(GUTTER, Math.min(top, vh - ph - GUTTER));
    let left = r.left;
    left = Math.max(GUTTER, Math.min(left, vw - pw - GUTTER));
    setPos({ top, left });
  }, []);

  useLayoutEffect(() => {
    if (!open) {
      setPos(null);
      return;
    }
    place();
  }, [open, place, content]);

  useEffect(() => {
    if (!open) return;
    const onScroll = () => close();
    const onResize = () => place();
    const onDocKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    const onDocPointer = (e: PointerEvent) => {
      const target = e.target as Node | null;
      if (target && (triggerRef.current?.contains(target) || popRef.current?.contains(target))) return;
      close();
    };
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onResize);
    document.addEventListener("pointerdown", onDocPointer);
    document.addEventListener("keydown", onDocKey);
    return () => {
      document.removeEventListener("keydown", onDocKey);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onResize);
      document.removeEventListener("pointerdown", onDocPointer);
    };
  }, [open, place, close]);

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        data-stat-trigger=""
        data-testid={testId}
        aria-label={ariaLabel}
        aria-describedby={open ? id : undefined}
        className="num font-semibold text-[var(--text-primary)] underline decoration-dotted decoration-[var(--text-muted)] underline-offset-[3px] cursor-help bg-transparent p-0 border-0 text-left shrink-0 whitespace-nowrap"
        onMouseEnter={() => {
          if (!pinned) schedule(true, OPEN_DELAY_MS);
        }}
        onMouseLeave={() => {
          if (!pinned && document.activeElement !== triggerRef.current) schedule(false, CLOSE_DELAY_MS);
        }}
        onFocus={() => {
          clearTimer();
          setOpen(true);
        }}
        onBlur={() => close()}
        onClick={(e) => {
          e.stopPropagation();
          clearTimer();
          if (open && pinned) {
            close();
          } else {
            setOpen(true);
            setPinned(true);
          }
        }}
        onKeyDown={(e) => {
          if (e.key === "Escape" && open) {
            e.preventDefault();
            e.stopPropagation();
            close();
          }
        }}
      >
        {children}
      </button>
      {open &&
        createPortal(
          <div
            ref={popRef}
            id={id}
            role="tooltip"
            data-testid={testId ? `${testId}-popover` : undefined}
            data-stat-trigger=""
            // Portals bubble synthetic events up the React tree: keep popover clicks away from the card.
            onClick={(e) => e.stopPropagation()}
            onMouseEnter={() => clearTimer()}
            onMouseLeave={() => {
              if (!pinned) schedule(false, CLOSE_DELAY_MS);
            }}
            className="fixed z-[1000] rounded-[6px] border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-2.5"
            style={{
              boxShadow: "var(--shadow-popover)",
              top: pos?.top ?? -9999,
              left: pos?.left ?? -9999,
              visibility: pos ? "visible" : "hidden",
            }}
          >
            {content}
          </div>,
          document.body
        )}
    </>
  );
}
