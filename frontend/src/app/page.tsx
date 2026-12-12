"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ConfirmSendDialog } from "@/components/ConfirmSendDialog";
import { AutomationSubnav } from "@/components/AutomationSubnav";
import { QueueStatusBanner } from "@/components/QueueStatusBanner";
import { StatusBadge } from "@/components/StatusBadge";
import { notifyToast } from "@/components/ToastViewport";
import { TruncatedText } from "@/components/TruncatedText";
import { api, PAGE_SIZE } from "@/lib/api";
import { formatDateTime, formatMoney } from "@/lib/format";
import type { DashboardSummary, EmailJob, InvoiceOutputFormat, OrderListItem } from "@/lib/types";

export default function DashboardPage() {
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [orders, setOrders] = useState<OrderListItem[]>([]);
  const [pendingOrders, setPendingOrders] = useState<OrderListItem[]>([]);
  const [pendingTotal, setPendingTotal] = useState(0);
  const [jobs, setJobs] = useState<EmailJob[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [confirmOpen, setConfirmOpen] = useState(false);
  const [idempotencyKey, setIdempotencyKey] = useState("");
  const [sendingBatch, setSendingBatch] = useState(false);
  const [sendBatchError, setSendBatchError] = useState<string | null>(null);

  const [sendingTest, setSendingTest] = useState(false);
  const [testNotice, setTestNotice] = useState<{ ok: boolean; text: string } | null>(null);
  const [checkingRenderer, setCheckingRenderer] = useState(false);

  const loadData = useCallback(async () => {
    try {
      // Only fetch what the dashboard shows: 5 recent rows each, plus one page of pending recipients.
      const [sum, ord, pending, hist] = await Promise.all([
        api.getDashboard(),
        api.listOrders({ limit: 5 }),
        api.listOrders({ status: "PENDING", limit: PAGE_SIZE }),
        api.getEmailHistory({ limit: 5 }),
      ]);
      setSummary(sum);
      setOrders(ord.items);
      setPendingOrders(pending.items);
      setPendingTotal(pending.total);
      setJobs(hist.items);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load dashboard.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  useEffect(() => {
    if (!summary || summary.in_progress === 0) return;
    const id = setInterval(() => {
      loadData();
    }, 2000);
    return () => clearInterval(id);
  }, [summary, loadData]);

  const openConfirmModal = () => {
    setIdempotencyKey(crypto.randomUUID());
    setSendBatchError(null);
    setConfirmOpen(true);
  };

  const handleConfirmSend = async (
    invoiceOutput?: InvoiceOutputFormat,
    useActiveTemplate?: boolean,
    overrideAuthGate?: boolean
  ) => {
    if (sendingBatch) return;
    setSendingBatch(true);
    setSendBatchError(null);
    try {
      const res = await api.sendBatch(
        idempotencyKey,
        undefined,
        invoiceOutput,
        useActiveTemplate,
        overrideAuthGate
      );
      setConfirmOpen(false);
      const okMsg = res.already_submitted
        ? `Batch was already queued (${res.total_jobs} jobs). Duplicate send prevented.`
        : `Queued ${res.total_jobs} invoice email${res.total_jobs === 1 ? "" : "s"} for SMTP delivery.`;
      setTestNotice({ ok: true, text: okMsg });
      notifyToast("success", okMsg);
      await loadData();
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Failed to start send batch.";
      setSendBatchError(errMsg);
      notifyToast("error", errMsg);
    } finally {
      setSendingBatch(false);
    }
  };

  const handleRecheckRenderer = async () => {
    if (checkingRenderer) return;
    setCheckingRenderer(true);
    try {
      const status = await api.recheckRendererHealth();
      setSummary((prev) =>
        prev
          ? {
              ...prev,
              renderer_available: status.available,
              renderer_html_pdf_ok: status.html_pdf_ok,
              renderer_pdf_image_ok: status.pdf_image_ok,
              renderer_engine: status.engine,
              renderer_detail: status.detail,
              renderer_checked_at: status.checked_at,
              api_status: status.api?.status || prev.api_status,
              worker_status: status.worker?.status || prev.worker_status,
              worker_detail: status.worker?.detail || prev.worker_detail,
              redis_status: status.redis?.status || prev.redis_status,
              redis_detail: status.redis?.detail || prev.redis_detail,
            }
          : prev
      );
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Could not check invoice renderer health.";
      setError(errMsg);
      notifyToast("error", errMsg);
    } finally {
      setCheckingRenderer(false);
    }
  };

  const handleSendTestToSelf = async () => {
    if (sendingTest) return;
    setSendingTest(true);
    setTestNotice(null);
    try {
      const job = await api.sendTestEmail();
      if (job.state === "ACCEPTED") {
        const okMsg = `Test email accepted for ${job.recipient} (${job.smtp_response || "250 OK"}).`;
        setTestNotice({ ok: true, text: okMsg });
        notifyToast("success", okMsg);
      } else {
        const failMsg = `Test email ${job.state.toLowerCase()}: ${job.error_detail || job.smtp_response || "Unknown SMTP error"}`;
        setTestNotice({ ok: false, text: failMsg });
        notifyToast("error", failMsg);
      }
      await loadData();
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Could not send test email.";
      setTestNotice({ ok: false, text: errMsg });
      notifyToast("error", errMsg);
    } finally {
      setSendingTest(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-[var(--text-primary)]">Dashboard</h1>
          <p className="mt-1 text-sm text-[var(--text-secondary)]">
            Monitor invoice delivery status, test your SMTP connection, and dispatch ready batches.
          </p>
        </div>

        <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
          <button
            type="button"
            disabled={sendingTest || !summary?.smtp_configured}
            onClick={handleSendTestToSelf}
            className="min-h-[44px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {sendingTest ? "Sending test…" : "Send test email to myself"}
          </button>
          <button
            type="button"
            disabled={loading || !summary || summary.ready_to_send === 0 || !summary.smtp_configured}
            onClick={openConfirmModal}
            className="min-h-[44px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            Send invoices{summary && summary.ready_to_send > 0 ? ` (${summary.ready_to_send})` : ""}
          </button>
        </div>
      </div>

      <AutomationSubnav />
      <QueueStatusBanner />

      {error && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--danger)] bg-[var(--danger-bg)] p-4 text-sm text-[var(--danger)]"
        >
          <span>
            <strong>Service issue:</strong> {error}. Make sure the MailNexa backend API, worker,
            and PDF renderer are running.
          </span>
          <button
            type="button"
            onClick={loadData}
            className="min-h-[36px] rounded-lg border border-[var(--danger)] bg-[var(--bg-surface)] px-3 py-1 text-xs font-semibold text-[var(--danger)]"
          >
            Retry
          </button>
        </div>
      )}

      {testNotice && (
        <div
          role="status"
          className={`rounded-xl border p-4 text-sm ${
            testNotice.ok
              ? "border-[var(--success)] bg-[var(--success-bg)] text-[var(--success)]"
              : "border-[var(--danger)] bg-[var(--danger-bg)] text-[var(--danger)]"
          }`}
        >
          {testNotice.text}
        </div>
      )}

      <section aria-label="Summary metrics" className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-4">
          <p className="text-sm font-medium text-[var(--text-secondary)]">Ready to send</p>
          <p className="mt-2 text-3xl font-bold text-[var(--text-primary)]">
            {summary ? summary.ready_to_send : "—"}
          </p>
          <p className="mt-1 text-xs text-[var(--text-secondary)]">
            Out of {summary ? summary.total_orders : 0} total orders
            {summary && (summary.cancelled_orders ?? 0) > 0
              ? ` (${summary.cancelled_orders} cancelled)`
              : ""}
          </p>
        </div>

        <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-4">
          <p className="text-sm font-medium text-[var(--text-secondary)]">Accepted by SMTP</p>
          <p className="mt-2 text-3xl font-bold text-[var(--success)]">
            {summary ? summary.accepted_emails : "—"}
          </p>
          <p className="mt-1 text-xs text-[var(--text-secondary)]">Confirmed 2xx SMTP responses</p>
        </div>

        <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-4">
          <p className="text-sm font-medium text-[var(--text-secondary)]">Rejected / Failed</p>
          <p className="mt-2 text-3xl font-bold text-[var(--danger)]">
            {summary ? summary.rejected_or_failed_emails : "—"}
          </p>
          <p className="mt-1 text-xs text-[var(--text-secondary)]">Inspect details in Email History</p>
        </div>

        <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-4">
          <p className="text-sm font-medium text-[var(--text-secondary)]">SMTP Server</p>
          <div className="mt-2 flex items-center justify-between gap-2">
            {summary?.smtp_configured ? (
              <StatusBadge status={summary.last_test_status || "PENDING"} />
            ) : (
              <StatusBadge status="FAILED" />
            )}
            <Link
              href="/settings"
              className="text-xs font-semibold text-[var(--accent)] underline hover:text-[var(--accent-hover)]"
            >
              Configure
            </Link>
          </div>
          <p className="mt-2 truncate text-xs text-[var(--text-secondary)]" title={summary?.smtp_host || ""}>
            {summary?.smtp_configured
              ? `${summary.smtp_host}:${summary.smtp_port}`
              : "No SMTP server saved yet"}
          </p>
        </div>
      </section>

      <section
        aria-label="System health"
        className="space-y-3 rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">
              System Health (API, Worker, Redis, PDF Renderer)
            </h2>
            <p className="text-xs text-[var(--text-secondary)]">
              Live status of MailNexa core services.
            </p>
          </div>
          <button
            type="button"
            disabled={checkingRenderer}
            onClick={handleRecheckRenderer}
            className="min-h-[36px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] disabled:opacity-50"
          >
            {checkingRenderer ? "Checking…" : "Re-check health"}
          </button>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-[var(--text-primary)]">Backend API</span>
              <StatusBadge status={error ? "DOWN" : (summary?.api_status || "UP").toUpperCase()} />
            </div>
            <p className="mt-1 text-[var(--text-secondary)]">
              {error ? error : "FastAPI server responding"}
            </p>
          </div>

          <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-[var(--text-primary)]">Send Worker</span>
              <StatusBadge status={error ? "DOWN" : (summary?.worker_status || "UP").toUpperCase()} />
            </div>
            <p className="mt-1 break-words text-[var(--text-secondary)]">
              {summary?.worker_detail || "Checking worker…"}
            </p>
          </div>

          <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-[var(--text-primary)]">Redis Broker</span>
              <StatusBadge status={error ? "DOWN" : (summary?.redis_status || "DOWN").toUpperCase()} />
            </div>
            <p className="mt-1 break-words text-[var(--text-secondary)]">
              {summary?.redis_detail || "Checking Redis…"}
            </p>
          </div>

          <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-[var(--text-primary)]">PDF Renderer</span>
              <StatusBadge
                status={
                  error || summary?.renderer_available === false ? "DOWN" : "UP"
                }
              />
            </div>
            <p className="mt-1 break-words text-[var(--text-secondary)]">
              {summary?.renderer_detail || "Checking Chromium & pdfium…"}
            </p>
          </div>
        </div>
      </section>

      {summary && (summary.smtp_sendouts?.length ?? 0) > 0 && (
        <section
          aria-label="SMTP account sendout counts"
          className="space-y-3 rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold text-[var(--text-primary)]">
                Sendout Count by SMTP Account
              </h2>
              <p className="text-xs text-[var(--text-secondary)]">
                Real-time sendout counts, accepted/failed totals, and per-account rate caps.
              </p>
            </div>
            <Link
              href="/settings"
              className="text-xs font-semibold text-[var(--accent)] underline hover:text-[var(--accent-hover)]"
            >
              Manage SMTP accounts
            </Link>
          </div>

          <div className="space-y-2 md:hidden">
            {summary.smtp_sendouts!.map((acct) => (
              <div
                key={acct.id}
                className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-xs"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate font-semibold text-[var(--text-primary)]">{acct.name}</p>
                    <p className="truncate text-[var(--text-secondary)]">
                      {acct.sender_email} · {acct.provider_label}
                    </p>
                  </div>
                  <StatusBadge status={acct.status} />
                </div>
                <div className="mt-2 grid grid-cols-3 gap-2 border-t border-[var(--border-color)] pt-2">
                  <div>
                    <span className="block text-[11px] text-[var(--text-secondary)]">Total sent</span>
                    <span className="font-semibold text-[var(--text-primary)]">{acct.sent_total}</span>
                  </div>
                  <div>
                    <span className="block text-[11px] text-[var(--text-secondary)]">Accepted</span>
                    <span className="font-semibold text-[var(--success)]">{acct.accepted_total}</span>
                  </div>
                  <div>
                    <span className="block text-[11px] text-[var(--text-secondary)]">Failed</span>
                    <span className="font-semibold text-[var(--danger)]">{acct.failed_total}</span>
                  </div>
                </div>
                <p className="mt-1.5 text-[11px] text-[var(--text-secondary)]">
                  Today: {acct.sent_today}/{acct.daily_limit} · Last min: {acct.sent_last_minute}/
                  {acct.per_minute_limit}
                </p>
              </div>
            ))}
          </div>

          <div className="hidden overflow-x-auto md:block">
            <table className="w-full border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-[var(--border-color)] text-xs font-semibold uppercase tracking-wide text-[var(--text-secondary)]">
                  <th className="py-2 pr-3">Account</th>
                  <th className="py-2 pr-3">Sender</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3 text-right">Total Sent</th>
                  <th className="py-2 pr-3 text-right">Accepted</th>
                  <th className="py-2 pr-3 text-right">Failed</th>
                  <th className="py-2 text-right">Today / Min Caps</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-color)]">
                {summary.smtp_sendouts!.map((acct) => (
                  <tr key={acct.id}>
                    <td className="py-2.5 pr-3 font-medium text-[var(--text-primary)]">
                      <div>{acct.name}</div>
                      <div className="text-xs text-[var(--text-secondary)]">{acct.provider_label}</div>
                    </td>
                    <td className="py-2.5 pr-3 text-xs text-[var(--text-secondary)]">
                      {acct.sender_email}
                    </td>
                    <td className="py-2.5 pr-3">
                      <StatusBadge status={acct.status} />
                    </td>
                    <td className="py-2.5 pr-3 text-right font-semibold text-[var(--text-primary)]">
                      {acct.sent_total}
                    </td>
                    <td className="py-2.5 pr-3 text-right font-semibold text-[var(--success)]">
                      {acct.accepted_total}
                    </td>
                    <td className="py-2.5 pr-3 text-right font-semibold text-[var(--danger)]">
                      {acct.failed_total}
                    </td>
                    <td className="py-2.5 text-right text-xs text-[var(--text-secondary)]">
                      {acct.sent_today}/{acct.daily_limit} day · {acct.sent_last_minute}/
                      {acct.per_minute_limit} min
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-base font-semibold text-[var(--text-primary)]">Recent orders</h2>
            <Link href="/orders" className="text-sm font-medium text-[var(--accent)] underline">
              View all
            </Link>
          </div>
          {orders.length === 0 ? (
            <div className="mt-4 rounded-lg border border-dashed border-[var(--border-color)] p-6 text-center">
              <p className="text-sm text-[var(--text-secondary)]">
                No orders yet. Upload a CSV file to generate orders and invoice numbers.
              </p>
              <Link
                href="/import"
                className="mt-3 inline-flex min-h-[44px] items-center rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] no-underline hover:bg-[var(--accent-hover)]"
              >
                Import CSV
              </Link>
            </div>
          ) : (
            <ul className="mt-4 divide-y divide-[var(--border-color)]">
              {orders.map((o) => (
                <li key={o.id} className="flex items-center justify-between gap-3 py-3 text-sm">
                  <div className="min-w-0">
                    <p className="font-semibold text-[var(--text-primary)]">
                      {o.order_number} · {o.invoice_number}
                    </p>
                    <p className="truncate text-[var(--text-secondary)]" title={o.customer_email}>
                      {o.customer_name} ({o.customer_email})
                    </p>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1">
                    <span className="font-semibold text-[var(--text-primary)]">
                      {formatMoney(o.grand_total, o.currency)}
                    </span>
                    <StatusBadge status={o.send_status} />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-base font-semibold text-[var(--text-primary)]">Recent email activity</h2>
            <Link href="/history" className="text-sm font-medium text-[var(--accent)] underline">
              View all
            </Link>
          </div>
          {jobs.length === 0 ? (
            <div className="mt-4 rounded-lg border border-dashed border-[var(--border-color)] p-6 text-center">
              <p className="text-sm text-[var(--text-secondary)]">
                No emails sent yet. Configure SMTP and send a test email or invoice batch.
              </p>
              <Link
                href="/settings"
                className="mt-3 inline-flex min-h-[44px] items-center rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] no-underline"
              >
                SMTP Settings
              </Link>
            </div>
          ) : (
            <ul className="mt-4 divide-y divide-[var(--border-color)]">
              {jobs.map((job) => (
                <li key={job.id} className="flex items-start justify-between gap-3 py-3 text-sm">
                  <div className="min-w-0 flex-1">
                    <TruncatedText
                      text={job.recipient}
                      className="font-semibold text-[var(--text-primary)]"
                    />
                    <p className="mt-0.5 text-xs text-[var(--text-secondary)]">
                      {job.is_test_email ? "Test email" : job.order_number || "Order"} ·{" "}
                      {formatDateTime(job.completed_at || job.queued_at)}
                    </p>
                    {job.smtp_response && (
                      <TruncatedText
                        text={job.smtp_response}
                        className="mt-0.5 text-xs text-[var(--text-secondary)]"
                      />
                    )}
                  </div>
                  <div className="shrink-0">
                    <StatusBadge status={job.state} />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      <ConfirmSendDialog
        open={confirmOpen}
        summary={summary}
        count={pendingTotal || (summary?.ready_to_send ?? 0)}
        recipients={pendingOrders}
        submitting={sendingBatch}
        error={sendBatchError}
        onCancel={() => setConfirmOpen(false)}
        onConfirm={handleConfirmSend}
      />
    </div>
  );
}
