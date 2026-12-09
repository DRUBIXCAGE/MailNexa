"use client";

import { useEffect, useRef } from "react";
import { formatDateTime, formatMoney, formatQty } from "@/lib/format";
import type { InvoicePreview } from "@/lib/types";

interface InvoicePreviewDialogProps {
  preview: InvoicePreview | null;
  loading: boolean;
  regenerating?: boolean;
  error: string | null;
  onClose: () => void;
  onRegeneratePreview?: (orderId: string) => void;
}

export function InvoicePreviewDialog({
  preview,
  loading,
  regenerating = false,
  error,
  onClose,
  onRegeneratePreview,
}: InvoicePreviewDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const open = loading || Boolean(preview) || Boolean(error);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="invoice-preview-title"
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      className="w-full max-w-2xl shadow-xl"
    >
      <div className="p-5 sm:p-6">
        <div className="flex items-start justify-between gap-4 border-b border-[var(--border-color)] pb-4">
          <div>
            <h1 id="invoice-preview-title" className="text-lg font-semibold text-[var(--text-primary)]">
              {preview
                ? `Invoice ${preview.invoice_number}${(preview.invoice_version ?? 1) > 1 ? ` (v${preview.invoice_version})` : ""}`
                : "Invoice Preview"}
            </h1>
            <p className="text-sm text-[var(--text-secondary)]">
              On-screen preview — PDFs are generated temporarily only at send time.
            </p>
          </div>
          <button
            type="button"
            autoFocus
            onClick={onClose}
            className="min-h-[44px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-2 text-sm font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
          >
            Close
          </button>
        </div>

        {loading && (
          <p className="py-8 text-center text-sm text-[var(--text-secondary)]">
            Loading invoice preview…
          </p>
        )}

        {error && (
          <p
            role="alert"
            className="mt-4 rounded-md border border-[var(--danger)] bg-[var(--danger-bg)] p-3 text-sm text-[var(--danger)]"
          >
            {error}
          </p>
        )}

        {preview && !loading && (
          <div className="mt-4 space-y-5 text-sm">
            <div className="grid grid-cols-1 gap-4 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-4 sm:grid-cols-2">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-[var(--text-secondary)]">
                  From
                </p>
                <p className="mt-1 font-semibold text-[var(--text-primary)]">{preview.sender_name}</p>
                <p className="text-[var(--text-secondary)]">{preview.sender_email}</p>
              </div>
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-[var(--text-secondary)]">
                  Bill To
                </p>
                <p className="mt-1 font-semibold text-[var(--text-primary)]">{preview.customer_name}</p>
                <p className="text-[var(--text-secondary)]">{preview.customer_email}</p>
                {preview.customer_address && (
                  <p className="mt-1 whitespace-pre-line text-[var(--text-secondary)]">
                    {preview.customer_address}
                  </p>
                )}
              </div>
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-[var(--text-secondary)]">
                  Order ID
                </p>
                <p className="mt-1 font-medium text-[var(--text-primary)]">{preview.order_number}</p>
              </div>
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-[var(--text-secondary)]">
                  Issued
                </p>
                <p className="mt-1 font-medium text-[var(--text-primary)]">
                  {formatDateTime(preview.issued_at)}
                </p>
              </div>
            </div>

            <div className="overflow-x-auto rounded-lg border border-[var(--border-color)]">
              <table className="w-full border-collapse text-sm">
                <thead className="bg-[var(--bg-subtle)] text-left text-xs uppercase text-[var(--text-secondary)]">
                  <tr>
                    <th className="px-3 py-2">Item</th>
                    <th className="px-3 py-2 text-right">Qty</th>
                    <th className="px-3 py-2 text-right">Unit Price</th>
                    <th className="px-3 py-2 text-right">Total</th>
                  </tr>
                </thead>
                <tbody>
                  {preview.items.map((item) => (
                    <tr key={item.id} className="border-t border-[var(--border-color)]">
                      <td className="px-3 py-2 font-medium text-[var(--text-primary)]">
                        {item.product_name}
                      </td>
                      <td className="px-3 py-2 text-right">{formatQty(item.quantity)}</td>
                      <td className="px-3 py-2 text-right">
                        {formatMoney(item.unit_price, preview.currency)}
                      </td>
                      <td className="px-3 py-2 text-right font-medium">
                        {formatMoney(item.line_total, preview.currency)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <dl className="ml-auto max-w-xs space-y-1.5 text-sm">
              <div className="flex justify-between">
                <dt className="text-[var(--text-secondary)]">Subtotal</dt>
                <dd>{formatMoney(preview.subtotal, preview.currency)}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-[var(--text-secondary)]">Tax</dt>
                <dd>{formatMoney(preview.tax, preview.currency)}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-[var(--text-secondary)]">Discount</dt>
                <dd>-{formatMoney(preview.discount, preview.currency)}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-[var(--text-secondary)]">Shipping</dt>
                <dd>{formatMoney(preview.shipping, preview.currency)}</dd>
              </div>
              <div className="flex justify-between border-t border-[var(--border-color)] pt-2 text-base font-bold">
                <dt>Grand Total</dt>
                <dd>{formatMoney(preview.grand_total, preview.currency)}</dd>
              </div>
            </dl>

            <div className="space-y-3 border-t border-[var(--border-color)] pt-4">
              {preview.template_differs_from_active && (
                <div className="rounded-lg border border-[var(--warning)] bg-[var(--warning-bg)] p-2.5 text-xs text-[var(--warning)]">
                  <strong>Order recorded:</strong> {preview.recorded_template_label} (
                  {preview.recorded_output_format}) · <strong>Active now:</strong>{" "}
                  {preview.active_template_label} ({preview.active_output_format})
                </div>
              )}
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="text-xs text-[var(--text-secondary)]">
                  <p>
                    <strong>Rendering with:</strong>{" "}
                    {preview.template_label || "Default (Blank Details Canvas)"}{" "}
                    <span className="ml-1 rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 font-medium text-[var(--text-primary)]">
                      {preview.preview_uses_active_template === false
                        ? "Batch-bound / Recorded"
                        : "Active"}
                    </span>
                  </p>
                  <p className="mt-0.5">
                    <strong>Output format:</strong> {preview.output_format || "pdf_text"}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  {onRegeneratePreview && (
                    <button
                      type="button"
                      disabled={regenerating}
                      onClick={() => onRegeneratePreview(preview.order_id)}
                      className="inline-flex min-h-[44px] items-center rounded-lg bg-[var(--accent)] px-3.5 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
                    >
                      {regenerating ? "Regenerating…" : "Regenerate preview"}
                    </button>
                  )}
                  <a
                    href={`/api/orders/${preview.order_id}/invoice-preview.pdf?use_active=${preview.preview_uses_active_template === false ? "false" : "true"}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex min-h-[44px] items-center rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm font-medium text-[var(--text-primary)] no-underline hover:bg-[var(--bg-subtle)]"
                  >
                    Open PDF ({preview.output_format || "pdf_text"})
                  </a>
                  <a
                    href={`/api/orders/${preview.order_id}/invoice-preview.pdf?use_active=true&output_format=${preview.output_format === "pdf_image" ? "pdf_text" : "pdf_image"}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex min-h-[44px] items-center rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3 py-2 text-xs font-medium text-[var(--text-primary)] no-underline hover:opacity-90"
                  >
                    Compare {preview.output_format === "pdf_image" ? "pdf_text" : "pdf_image"}
                  </a>
                </div>
              </div>
            </div>
          </div>
        )}
      </div>
    </dialog>
  );
}
