"use client";

import { useEffect, useRef, useState } from "react";
import { StatusBadge } from "./StatusBadge";
import { api } from "@/lib/api";
import type { AuthGateCheck, DashboardSummary, InvoiceOutputFormat } from "@/lib/types";

export interface SendRecipientSummary {
  order_number: string;
  customer_name: string;
  customer_email: string;
  invoice_number?: string | null;
  invoice_version?: number;
  use_active_template?: boolean;
  template_differs_from_active?: boolean;
  recorded_template_label?: string;
  recorded_output_format?: string;
  active_template_label?: string;
  active_output_format?: string;
  effective_template_label?: string;
  effective_output_format?: string;
}

interface ConfirmSendDialogProps {
  open: boolean;
  summary: DashboardSummary | null;
  count: number;
  recipients?: SendRecipientSummary[];
  submitting: boolean;
  error: string | null;
  onCancel: () => void;
  onConfirm: (
    invoiceOutput?: InvoiceOutputFormat,
    useActiveTemplate?: boolean,
    overrideAuthGate?: boolean
  ) => void;
}

export function ConfirmSendDialog({
  open,
  summary,
  count,
  recipients,
  submitting,
  error,
  onCancel,
  onConfirm,
}: ConfirmSendDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [outputOverride, setOutputOverride] = useState<"" | InvoiceOutputFormat>("");
  const [forceGlobalActive, setForceGlobalActive] = useState(false);
  const [authGate, setAuthGate] = useState<AuthGateCheck | null>(null);
  const [overrideAuthGate, setOverrideAuthGate] = useState(false);

  const batchBoundCount = recipients?.filter((r) => r.use_active_template === false).length ?? 0;
  const activeCount = (recipients?.length ?? 0) - batchBoundCount;
  const activeTplText =
    recipients?.find((r) => r.active_template_label)?.active_template_label ||
    "Currently active template";
  const activeFmtText =
    recipients?.find((r) => r.active_output_format)?.active_output_format || "default format";

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      setOutputOverride("");
      setForceGlobalActive(false);
      setOverrideAuthGate(false);
      setAuthGate(null);
      api.getAuthGateStatus().then(setAuthGate).catch(() => setAuthGate(null));
      dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  const blockedDomains = authGate?.auth_gate_enabled
    ? authGate.domains.filter((d) => !d.passed)
    : [];
  const authGateBlocked = blockedDomains.length > 0 && !overrideAuthGate;

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="confirm-send-title"
      onCancel={(e) => {
        e.preventDefault();
        if (!submitting) onCancel();
      }}
      className="w-full max-w-lg shadow-xl"
    >
      <div className="p-5 sm:p-6">
        <h1 id="confirm-send-title" className="text-lg font-semibold text-[var(--text-primary)]">
          Confirm invoice batch send
        </h1>
        <p className="mt-1 text-sm text-[var(--text-secondary)]">
          Review the delivery summary before MailNexa generates PDFs and sends emails through your SMTP server.
        </p>

        <dl className="mt-4 space-y-3 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-4 text-sm">
          <div className="flex items-center justify-between gap-3">
            <dt className="text-[var(--text-secondary)]">Invoices to send</dt>
            <dd className="font-semibold text-[var(--text-primary)]">{count}</dd>
          </div>
          <div className="flex items-center justify-between gap-3">
            <dt className="text-[var(--text-secondary)]">SMTP server</dt>
            <dd className="min-w-0 truncate font-medium text-[var(--text-primary)]">
              {summary?.smtp_configured
                ? `${summary.smtp_host}:${summary.smtp_port} (${summary.security_mode})`
                : "Not configured"}
            </dd>
          </div>
          <div className="flex items-center justify-between gap-3">
            <dt className="text-[var(--text-secondary)]">Sender address</dt>
            <dd className="min-w-0 truncate font-medium text-[var(--text-primary)]">
              {summary?.sender_email || "Not configured"}
            </dd>
          </div>
          <div className="flex items-center justify-between gap-3">
            <dt className="text-[var(--text-secondary)]">Last SMTP test</dt>
            <dd>
              {summary?.last_test_status ? (
                <StatusBadge status={summary.last_test_status} />
              ) : (
                <span className="text-[var(--text-secondary)]">Not tested yet</span>
              )}
            </dd>
          </div>
        </dl>

        {recipients && recipients.length > 0 && (
          <div className="mt-4">
            <p className="mb-1.5 text-xs font-medium text-[var(--text-secondary)]">
              Recipients ({recipients.length})
            </p>
            <ul className="max-h-36 space-y-1.5 overflow-y-auto rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-2.5 text-xs">
              {recipients.map((r) => (
                <li key={r.order_number} className="flex items-center justify-between gap-2">
                  <span className="min-w-0 truncate text-[var(--text-primary)]" title={`${r.customer_name} <${r.customer_email}>`}>
                    <strong>{r.customer_name}</strong> · {r.customer_email}
                  </span>
                  <span className="shrink-0 text-[var(--text-secondary)]">
                    {r.order_number}
                    {(r.invoice_version ?? 1) > 1 ? ` (v${r.invoice_version})` : ""}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}

        <div className="mt-4 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-xs">
          <label className="flex cursor-pointer items-start gap-2.5">
            <input
              type="checkbox"
              checked={forceGlobalActive}
              onChange={(e) => setForceGlobalActive(e.target.checked)}
              className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--accent)]"
            />
            <span className="text-[var(--text-primary)]">
              <strong>Override all orders to currently active template &amp; format</strong>
              <span className="mt-0.5 block text-[var(--text-secondary)]">
                {forceGlobalActive
                  ? `Forces every invoice in this batch to use ${activeTplText} (${activeFmtText}).`
                  : batchBoundCount > 0
                  ? `Following per-order/batch settings (${batchBoundCount} batch-bound, ${activeCount} using global active template).`
                  : `Uses ${activeTplText} (${activeFmtText}) for every order in this batch.`}
              </span>
            </span>
          </label>
        </div>

        <div className="mt-4">
          <label
            htmlFor="batch-output-format"
            className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
          >
            Invoice PDF output format (optional per-send override)
          </label>
          <select
            id="batch-output-format"
            value={outputOverride}
            onChange={(e) => setOutputOverride(e.target.value as "" | InvoiceOutputFormat)}
            className="mn-select text-sm"
          >
            <option value="">Use template / default setting</option>
            <option value="pdf_text">pdf_text — Selectable text PDF</option>
            <option value="pdf_image">pdf_image — 200 DPI image-only PDF (no selectable text)</option>
          </select>
        </div>

        {blockedDomains.length > 0 && (
          <div className="mt-4 rounded-lg border border-[var(--warning)] bg-[var(--warning-bg)] p-3 text-xs text-[var(--warning)]">
            <p className="font-semibold">
              Domain authentication gate blocked ({blockedDomains.map((d) => d.domain).join(", ")})
            </p>
            <ul className="mt-1 list-disc pl-4 space-y-0.5">
              {blockedDomains.map((d) => (
                <li key={d.domain}>
                  <strong>{d.domain}:</strong> {d.reasons.join("; ")}
                </li>
              ))}
            </ul>
            {authGate?.override_allowed && (
              <label className="mt-2.5 flex cursor-pointer items-center gap-2 text-[var(--text-primary)] font-medium">
                <input
                  type="checkbox"
                  checked={overrideAuthGate}
                  onChange={(e) => setOverrideAuthGate(e.target.checked)}
                  className="h-4 w-4 accent-[var(--accent)]"
                />
                <span>Override authentication gate &amp; send anyway</span>
              </label>
            )}
          </div>
        )}

        {!summary?.smtp_configured && (
          <p className="mt-3 rounded-md border border-[var(--danger)] bg-[var(--danger-bg)] p-3 text-sm text-[var(--danger)]">
            SMTP settings are missing. Configure your SMTP server before sending invoices.
          </p>
        )}

        {error && (
          <p
            role="alert"
            className="mt-3 rounded-md border border-[var(--danger)] bg-[var(--danger-bg)] p-3 text-sm text-[var(--danger)]"
          >
            {error}
          </p>
        )}

        <div className="mt-6 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <button
            type="button"
            autoFocus
            disabled={submitting}
            onClick={onCancel}
            className="min-h-[44px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={submitting || !summary?.smtp_configured || count === 0 || authGateBlocked}
            onClick={() =>
              onConfirm(
                outputOverride || undefined,
                forceGlobalActive ? true : undefined,
                overrideAuthGate || undefined
              )
            }
            className="min-h-[44px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {submitting ? "Sending batch…" : `Send ${count} invoice${count === 1 ? "" : "s"}`}
          </button>
        </div>
      </div>
    </dialog>
  );
}
