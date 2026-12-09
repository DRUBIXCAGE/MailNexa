"use client";

import { useEffect, useState } from "react";

export type ToastKind = "success" | "error";

interface ToastItem {
  id: number;
  kind: ToastKind;
  text: string;
}

const TOAST_EVENT = "mailnexa:toast";
let nextToastId = 1;

export function notifyToast(kind: ToastKind, text: string): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(
    new CustomEvent<{ kind: ToastKind; text: string }>(TOAST_EVENT, {
      detail: { kind, text },
    })
  );
}

export function ToastViewport() {
  const [items, setItems] = useState<ToastItem[]>([]);

  useEffect(() => {
    const handler = (ev: Event) => {
      const detail = (ev as CustomEvent<{ kind: ToastKind; text: string }>).detail;
      if (!detail?.text) return;
      const id = nextToastId++;
      setItems((prev) => [...prev.slice(-3), { id, kind: detail.kind, text: detail.text }]);
      window.setTimeout(() => {
        setItems((prev) => prev.filter((item) => item.id !== id));
      }, 6500);
    };
    window.addEventListener(TOAST_EVENT, handler);
    return () => window.removeEventListener(TOAST_EVENT, handler);
  }, []);

  if (items.length === 0) return null;

  return (
    <div
      aria-live="polite"
      className="pointer-events-none fixed inset-x-4 bottom-4 z-50 flex flex-col gap-2 sm:inset-x-auto sm:right-5 sm:w-full sm:max-w-md"
    >
      {items.map((item) => (
        <div
          key={item.id}
          role={item.kind === "error" ? "alert" : "status"}
          className={`pointer-events-auto flex items-start justify-between gap-3 rounded-xl border p-3.5 text-sm shadow-lg ${
            item.kind === "error"
              ? "border-[var(--danger)] bg-[var(--danger-bg)] text-[var(--danger)]"
              : "border-[var(--success)] bg-[var(--success-bg)] text-[var(--success)]"
          }`}
        >
          <span className="min-w-0 flex-1 break-words font-medium">{item.text}</span>
          <button
            type="button"
            aria-label="Dismiss notification"
            onClick={() => setItems((prev) => prev.filter((t) => t.id !== item.id))}
            className="shrink-0 rounded px-1.5 py-0.5 text-xs font-bold opacity-80 hover:opacity-100"
          >
            ✕
          </button>
        </div>
      ))}
    </div>
  );
}
