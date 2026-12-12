"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { StatusBadge } from "@/components/StatusBadge";
import { api } from "@/lib/api";
import type { BulkResendRequest, BulkResendResult, InvoiceOutputFormat, SmtpAccount } from "@/lib/types";

interface BulkResendDialogProps {
  open: boolean;
  /** Email History rows (job ids) or Orders (order ids); either or both. */
  jobIds?: string[];
  orderIds?: string[];
  accounts: SmtpAccount[];
  onClose: () => void;
  onDone: (result: BulkResendResult) => void;
}

const field = "mb-1 block text-xs font-medium text-[var(--text-secondary)]";
const DELIVERED = new Set(["ACCEPTED", "SENT", "BOUNCED"]);

export function BulkResendDialog({ open, jobIds, orderIds, accounts, onClose, onDone }: BulkResendDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [idemKey, setIdemKey] = useState("");
  const [smtpId, setSmtpId] = useState("");
  const [format, setFormat] = useState<"" | InvoiceOutputFormat>("");
  const [template, setTemplate] = useState<"" | "active" | "original">("");
  const [subject, setSubject] = useState("");
  const [scheduleLater, setScheduleLater] = useState(false);
  const [scheduleAt, setScheduleAt] = useState("");
  const [overrides, setOverrides] = useState<Record<string, string>>({});
  const [liftSuppression, setLiftSuppression] = useState(false);
  const [preview, setPreview] = useState<BulkResendResult | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      setIdemKey(crypto.randomUUID());
      setSmtpId("");
      setFormat("");
      setTemplate("");
      setSubject("");
      setScheduleLater(false);
      setScheduleAt("");
      setOverrides({});
      setLiftSuppression(false);
      setPreview(null);
      setError(null);
      dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  const cleanOverrides = useMemo(
    () => Object.fromEntries(Object.entries(overrides).filter(([, v]) => v.trim())),
    [overrides]
  );

  const buildBody = (dryRun: boolean): BulkResendRequest => ({
    idempotency_key: idemKey,
    job_ids: jobIds && jobIds.length ? jobIds : undefined,
    order_ids: orderIds && orderIds.length ? orderIds : undefined,
    smtp_account_id: smtpId || null,
    invoice_output: format || null,
    use_active_template: template === "" ? null : template === "active",
    custom_subject: subject.trim() || null,
    scheduled_at: scheduleLater && scheduleAt ? new Date(scheduleAt).toISOString() : null,
    recipient_overrides: cleanOverrides,
    remove_from_suppression: liftSuppression,
    dry_run: dryRun,
  });

  // Live preview: re-check whenever an option that changes who gets sent changes.
  useEffect(() => {
    if (!open || !idemKey) return;
    let cancelled = false;
    setPreviewing(true);
    const t = setTimeout(() => {
      api
        .bulkResend(buildBody(true))
        .then((res) => {
          if (!cancelled) {
            setPreview(res);
            setError(null);
          }
        })
        .catch((err) => {
          if (!cancelled) setError(err instanceof Error ? err.message : "Preview failed.");
        })
        .finally(() => {
          if (!cancelled) setPreviewing(false);
        });
    }, 350);
    return () => {
      cancelled = true;
      clearTimeout(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, idemKey, smtpId, cleanOverrides, liftSuppression]);

  const handleSubmit = async () => {
    if (submitting || !preview || preview.will_send === 0) return;
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.bulkResend(buildBody(false));
      onDone(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Bulk resend failed.");
    } finally {
      setSubmitting(false);
    }
  };

  const selectedAcct = accounts.find((a) => a.id === smtpId);
  const items = preview?.items ?? [];
  const deliveredCount = items.filter((i) => i.action === "send" && DELIVERED.has(i.current_state.toUpperCase())).length;
  const supersedeCount = items.reduce((n, i) => n + (i.action === "send" ? i.supersedes : 0), 0);
  const hasSuppressed = items.some((i) => i.issues.includes("suppressed"));
  const total = (jobIds?.length ?? 0) + (orderIds?.length ?? 0);
  const minSchedule = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16);

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="bulk-resend-title"
      onCancel={(e) => {
        e.preventDefault();
        if (!submitting) onClose();
      }}
      className="w-full max-w-4xl shadow-xl"
    >
      <div className="space-y-4 p-5 sm:p-6">
        <div>
          <h1 id="bulk-resend-title" className="text-lg font-semibold text-[var(--text-primary)]">
            Bulk resend ({total} selected)
          </h1>
          <p className="mt-1 text-sm text-[var(--text-secondary)]">
            Choose what to change for this resend. Leave an option on &quot;Keep&quot; to use each order&apos;s current
            setting. Any queued attempt for the same order is replaced, so nobody gets two copies.
          </p>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <div>
            <label htmlFor="br-smtp" className={field}>SMTP account</label>
            <select id="br-smtp" value={smtpId} onChange={(e) => setSmtpId(e.target.value)} className="mn-select text-sm">
              <option value="">Keep each order&apos;s account</option>
              {accounts.map((a) => (
                <option key={a.id} value={a.id} disabled={a.status === "PAUSED"}>
                  {a.name} ({a.sender_email}){a.status === "PAUSED" ? " (paused)" : ""}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="br-format" className={field}>PDF format</label>
            <select
              id="br-format"
              value={format}
              onChange={(e) => setFormat(e.target.value as "" | InvoiceOutputFormat)}
              className="mn-select text-sm"
            >
              <option value="">Keep each order&apos;s format</option>
              <option value="pdf_text">Text PDF (selectable text)</option>
              <option value="pdf_image">Image PDF (200 DPI)</option>
            </select>
          </div>
          <div>
            <label htmlFor="br-tpl" className={field}>Template</label>
            <select
              id="br-tpl"
              value={template}
              onChange={(e) => setTemplate(e.target.value as "" | "active" | "original")}
              className="mn-select text-sm"
            >
              <option value="">Keep each order&apos;s choice</option>
              <option value="active">Use currently active template</option>
              <option value="original">Use each order&apos;s original template</option>
            </select>
          </div>
          <div className="sm:col-span-2">
            <label htmlFor="br-subject" className={field}>Email subject (optional, this resend only)</label>
            <input
              id="br-subject"
              type="text"
              maxLength={500}
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              placeholder="Leave empty to use your normal subject"
              className="mn-input text-sm"
            />
          </div>
          <div>
            <span className={field}>When</span>
            <div className="flex items-center gap-3 text-sm text-[var(--text-primary)]">
              <label className="flex items-center gap-1.5">
                <input type="radio" checked={!scheduleLater} onChange={() => setScheduleLater(false)} className="accent-[var(--accent)]" />
                Now
              </label>
              <label className="flex items-center gap-1.5">
                <input type="radio" checked={scheduleLater} onChange={() => setScheduleLater(true)} className="accent-[var(--accent)]" />
                Later
              </label>
            </div>
            {scheduleLater && (
              <input
                type="datetime-local"
                aria-label="Send at"
                min={minSchedule}
                value={scheduleAt}
                onChange={(e) => setScheduleAt(e.target.value)}
                className="mn-input mt-1 text-sm"
              />
            )}
          </div>
        </div>

        {selectedAcct && (
          <p className="rounded-lg border border-[var(--warning)] bg-[var(--warning-bg)] p-3 text-xs text-[var(--warning)]">
            These orders will be moved to <strong>{selectedAcct.name}</strong> and sent from{" "}
            <strong>{selectedAcct.sender_email}</strong>. Domain checks are bypassed for this resend, so make sure
            this sender is right for these customers.
          </p>
        )}
        {deliveredCount > 0 && (
          <p className="rounded-lg border border-[var(--warning)] bg-[var(--warning-bg)] p-3 text-xs text-[var(--warning)]">
            {deliveredCount} of these were already delivered. Those customers will receive another copy.
          </p>
        )}
        {hasSuppressed && (
          <label className="flex items-start gap-2 text-sm text-[var(--text-primary)]">
            <input
              type="checkbox"
              checked={liftSuppression}
              onChange={(e) => setLiftSuppression(e.target.checked)}
              className="mt-0.5 h-4 w-4 accent-[var(--accent)]"
            />
            <span>
              Remove suppressed addresses from the suppression list and send to them
              <span className="block text-xs text-[var(--text-secondary)]">
                They were suppressed after a bounce, complaint or unsubscribe. Only do this if you&apos;re sure the address is good now.
              </span>
            </span>
          </label>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
          <span className="text-[var(--text-secondary)]">
            {previewing && !preview ? (
              "Checking selection…"
            ) : preview ? (
              <>
                <strong className="text-[var(--success)]">{preview.will_send}</strong> will be sent
                {preview.skipped > 0 && (
                  <>
                    , <strong className="text-[var(--danger)]">{preview.skipped}</strong> skipped
                  </>
                )}
                {supersedeCount > 0 && `, replacing ${supersedeCount} queued attempt${supersedeCount === 1 ? "" : "s"}`}
                {previewing && " (updating…)"}
              </>
            ) : null}
          </span>
        </div>

        <div className="max-h-[38vh] overflow-auto rounded-lg border border-[var(--border-color)]">
          <table className="mn-table w-full text-sm">
            <thead>
              <tr className="text-xs font-semibold uppercase tracking-wide text-[var(--text-secondary)]">
                <th>Order</th>
                <th>Recipient</th>
                <th>Now</th>
                <th>Result</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item, idx) => {
                const editable = Boolean(item.order_id) && (item.issues.includes("invalid") || overrides[item.order_id!] !== undefined);
                return (
                  <tr key={`${item.order_id ?? "x"}-${idx}`}>
                    <td className="whitespace-nowrap font-medium text-[var(--text-primary)]">{item.order_number || "—"}</td>
                    <td>
                      {editable ? (
                        <input
                          type="email"
                          aria-label={`Corrected email for ${item.order_number}`}
                          value={overrides[item.order_id!] ?? item.recipient}
                          onChange={(e) => setOverrides((o) => ({ ...o, [item.order_id!]: e.target.value }))}
                          className="mn-input min-w-[220px] text-sm"
                        />
                      ) : (
                        <span className="text-[var(--text-primary)]">
                          {item.recipient}
                          {item.order_id && (
                            <button
                              type="button"
                              onClick={() => setOverrides((o) => ({ ...o, [item.order_id!]: item.recipient }))}
                              className="ml-2 text-xs text-[var(--accent)] underline"
                            >
                              edit
                            </button>
                          )}
                        </span>
                      )}
                      {item.new_recipient && (
                        <div className="text-xs text-[var(--success)]">
                          {item.issues.includes("autocorrected") ? "Typo auto-fixed → " : "Will update to "}
                          {item.new_recipient}
                        </div>
                      )}
                    </td>
                    <td>
                      <StatusBadge status={item.current_state} />
                    </td>
                    <td className="text-xs">
                      {item.action === "send" ? (
                        <span className="font-semibold text-[var(--success)]">
                          Send{item.supersedes ? " (replaces queued)" : ""}
                        </span>
                      ) : (
                        <span className="text-[var(--danger)]">Skip: {item.reason}</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {error && (
          <div role="alert" className="rounded-lg border border-[var(--danger)] bg-[var(--danger-bg)] p-3 text-sm text-[var(--danger)]">
            {error}
          </div>
        )}

        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            className="min-h-[44px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] disabled:opacity-50"
          >
            Close
          </button>
          <button
            type="button"
            disabled={submitting || previewing || !preview || preview.will_send === 0 || (scheduleLater && !scheduleAt)}
            onClick={handleSubmit}
            className="min-h-[44px] rounded-lg bg-[var(--accent)] px-5 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {submitting
              ? "Queueing…"
              : `${scheduleLater ? "Schedule" : "Resend"} ${preview?.will_send ?? 0} email${preview?.will_send === 1 ? "" : "s"}`}
          </button>
        </div>
      </div>
    </dialog>
  );
}
