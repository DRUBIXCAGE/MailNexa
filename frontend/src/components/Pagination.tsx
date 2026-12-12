"use client";

interface PaginationProps {
  page: number; // 0-based
  pageSize: number;
  total: number;
  onPageChange: (page: number) => void;
  disabled?: boolean;
}

export function Pagination({ page, pageSize, total, onPageChange, disabled }: PaginationProps) {
  const pageCount = Math.max(1, Math.ceil(total / pageSize));
  const from = total === 0 ? 0 : page * pageSize + 1;
  const to = Math.min(total, (page + 1) * pageSize);
  const btn =
    "rounded-md border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1.5 text-sm font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] disabled:cursor-not-allowed disabled:opacity-40";

  return (
    <div className="flex flex-col items-center justify-between gap-2 sm:flex-row">
      <p className="text-sm text-[var(--text-secondary)]">
        Showing <span className="font-semibold text-[var(--text-primary)]">{from}</span>–
        <span className="font-semibold text-[var(--text-primary)]">{to}</span> of{" "}
        <span className="font-semibold text-[var(--text-primary)]">{total}</span>
      </p>
      <div className="flex items-center gap-2">
        <button type="button" className={btn} disabled={disabled || page === 0} onClick={() => onPageChange(0)}>
          « First
        </button>
        <button type="button" className={btn} disabled={disabled || page === 0} onClick={() => onPageChange(page - 1)}>
          ‹ Prev
        </button>
        <span className="text-sm text-[var(--text-secondary)]">
          Page {page + 1} / {pageCount}
        </span>
        <button
          type="button"
          className={btn}
          disabled={disabled || page + 1 >= pageCount}
          onClick={() => onPageChange(page + 1)}
        >
          Next ›
        </button>
        <button
          type="button"
          className={btn}
          disabled={disabled || page + 1 >= pageCount}
          onClick={() => onPageChange(pageCount - 1)}
        >
          Last »
        </button>
      </div>
    </div>
  );
}
