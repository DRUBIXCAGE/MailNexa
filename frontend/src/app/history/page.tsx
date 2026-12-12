"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { StatusBadge } from "@/components/StatusBadge";
import { notifyToast } from "@/components/ToastViewport";
import { TruncatedText } from "@/components/TruncatedText";
import { BulkResendDialog } from "@/components/BulkResendDialog";
import { Pagination } from "@/components/Pagination";
import { QueueStatusBanner } from "@/components/QueueStatusBanner";
import { api, PAGE_SIZE } from "@/lib/api";
import { formatDateTime, localToday } from "@/lib/format";
import type { EmailJob, ProviderPreset, SmtpAccount, SystemHealthResponse } from "@/lib/types";

export default function EmailHistoryPage() {
  const [jobs, setJobs] = useState<EmailJob[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [accounts, setAccounts] = useState<SmtpAccount[]>([]);
  const [providers, setProviders] = useState<ProviderPreset[]>([]);
  const [health, setHealth] = useState<SystemHealthResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [resendingId, setResendingId] = useState<string | null>(null);
  const [flushingQueued, setFlushingQueued] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [bulkOpen, setBulkOpen] = useState(false);
  const [queueRefresh, setQueueRefresh] = useState(0);

  // Active filters
  const [statusFilter, setStatusFilter] = useState("");
  const [search, setSearch] = useState("");
  // Default view: today's attempts only (fast); "All dates" clears it.
  const [dateFrom, setDateFrom] = useState(() => localToday());
  const [dateTo, setDateTo] = useState(() => localToday());
  const [accountFilter, setAccountFilter] = useState("");
  const [providerFilter, setProviderFilter] = useState("");

  const activeFilters = {
    status: statusFilter || undefined,
    search: search.trim() || undefined,
    date_from: dateFrom || undefined,
    date_to: dateTo || undefined,
    smtp_account_id: accountFilter || undefined,
    provider: providerFilter || undefined,
  };

  const hasFilters = Boolean(
    statusFilter || search.trim() || dateFrom || dateTo || accountFilter || providerFilter
  );

  const loadHistory = useCallback(async () => {
    try {
      const [data, accts, provs, sysHealth] = await Promise.all([
        api.getEmailHistory({ ...activeFilters, limit: PAGE_SIZE, offset: page * PAGE_SIZE }),
        api.listSmtpAccounts(),
        api.listSmtpProviders(),
        api.getHealth().catch(() => null),
      ]);
      setJobs(data.items);
      setTotal(data.total);
      setAccounts(accts);
      setProviders(provs);
      if (sysHealth) setHealth(sysHealth);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load email history.");
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [statusFilter, search, dateFrom, dateTo, accountFilter, providerFilter, page]);

  // Any filter change starts again from page 1.
  useEffect(() => {
    setPage(0);
  }, [statusFilter, search, dateFrom, dateTo, accountFilter, providerFilter]);

  useEffect(() => {
    loadHistory();
  }, [loadHistory]);

  const hasActiveJobs = jobs.some((j) => j.state === "QUEUED" || j.state === "SENDING");

  // Bulk resend selection: any order email on this page that isn't a test email or cancelled order.
  const isResendable = (j: EmailJob) =>
    !j.is_test_email && Boolean(j.order_id) && j.order_status?.toUpperCase() !== "CANCELLED";
  const resendable = jobs.filter(isResendable);
  const selectedOnPage = resendable.filter((j) => selected.has(j.id));
  const allSelected = resendable.length > 0 && selectedOnPage.length === resendable.length;
  const toggleOne = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const toggleAll = () => setSelected(allSelected ? new Set() : new Set(resendable.map((j) => j.id)));

  // Keep selection limited to rows still visible after a reload / page change.
  useEffect(() => {
    setSelected((prev) => {
      const visible = new Set(jobs.map((j) => j.id));
      const next = new Set([...prev].filter((id) => visible.has(id)));
      return next.size === prev.size ? prev : next;
    });
  }, [jobs]);

  useEffect(() => {
    if (!hasActiveJobs) return;
    const id = setInterval(() => {
      loadHistory();
    }, 2000);
    return () => clearInterval(id);
  }, [hasActiveJobs, loadHistory]);

  const handleClearFilters = () => {
    setStatusFilter("");
    setSearch("");
    setDateFrom("");
    setDateTo("");
    setAccountFilter("");
    setProviderFilter("");
  };

  const today = localToday();
  const isTodayView = dateFrom === today && dateTo === today;
  const showToday = () => {
    setDateFrom(today);
    setDateTo(today);
  };
  const showAllDates = () => {
    setDateFrom("");
    setDateTo("");
  };

  const handleResend = async (job: EmailJob) => {
    if (resendingId || job.is_test_email || job.order_status?.toUpperCase() === "CANCELLED") return;
    setResendingId(job.id);
    setError(null);
    setNotice(null);
    try {
      const newJob = await api.resendFromHistory(job.id);
      setNotice(
        `Resent ${job.order_number || "order"} (${job.invoice_number || "invoice"}) through assigned SMTP -> new attempt state: ${newJob.state}.`
      );
      await loadHistory();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not resend invoice.");
    } finally {
      setResendingId(null);
    }
  };

  const queuedCount = jobs.filter((j) => j.state === "QUEUED").length;
  const workerOrRedisDown = Boolean(
    health && (health.worker?.status !== "up" || health.redis?.status !== "up")
  );

  const handleDispatchQueued = async () => {
    if (flushingQueued) return;
    setFlushingQueued(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.dispatchQueuedEmails();
      const msg =
        res.queued_found === 0
          ? "No due queued emails were waiting."
          : `Dispatched ${res.dispatched} queued email(s) via ${res.mode === "background_fallback" ? "background fallback" : res.mode}.`;
      setNotice(msg);
      notifyToast("success", msg);
      await loadHistory();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Could not process queued emails.";
      setError(msg);
      notifyToast("error", msg);
    } finally {
      setFlushingQueued(false);
    }
  };

  const exportUrl = api.buildEmailHistoryExportUrl(activeFilters);

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-[var(--text-primary)]">
            Email History
          </h1>
          <p className="mt-1 text-sm text-[var(--text-secondary)]">
            Inspect real SMTP server responses, templates/formats used, filter delivery logs,
            export CSV, and resend non-cancelled invoices.
          </p>
        </div>

        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={selectedOnPage.length === 0}
            onClick={() => setBulkOpen(true)}
            className="min-h-[44px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            Bulk resend ({selectedOnPage.length})
          </button>
          <a
            href={exportUrl}
            className="inline-flex min-h-[44px] items-center rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] no-underline hover:bg-[var(--bg-subtle)]"
          >
            Export CSV
          </a>
          <button
            type="button"
            onClick={loadHistory}
            className="min-h-[44px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
          >
            Refresh
          </button>
        </div>
      </div>

      {/* Filters bar */}
      <section
        aria-label="Filter email history"
        className="space-y-3 rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-4"
      >
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
          <div>
            <label htmlFor="hist-status" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Status
            </label>
            <select
              id="hist-status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="mn-select text-sm"
            >
              <option value="">All statuses</option>
              <option value="ACCEPTED">Accepted</option>
              <option value="QUEUED">Queued</option>
              <option value="SENDING">Sending</option>
              <option value="RETRYING">Retrying</option>
              <option value="BOUNCED">Bounced</option>
              <option value="FAILED">Failed / Rejected</option>
              <option value="INVALID">Invalid Email</option>
              <option value="SUPPRESSED">Suppressed</option>
            </select>
          </div>

          <div>
            <label htmlFor="hist-search" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Recipient / Order ID
            </label>
            <input
              id="hist-search"
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="name@example.com"
              className="mn-input text-sm"
            />
          </div>

          <div>
            <label htmlFor="hist-from" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              From date
            </label>
            <input
              id="hist-from"
              type="date"
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              className="mn-input text-sm"
            />
          </div>

          <div>
            <label htmlFor="hist-to" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              To date
            </label>
            <input
              id="hist-to"
              type="date"
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              className="mn-input text-sm"
            />
          </div>

          <div>
            <label htmlFor="hist-provider" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Provider
            </label>
            <select
              id="hist-provider"
              value={providerFilter}
              onChange={(e) => setProviderFilter(e.target.value)}
              className="mn-select text-sm"
            >
              <option value="">All providers</option>
              {providers.map((p) => (
                <option key={p.key} value={p.key}>
                  {p.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="hist-account" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              SMTP Account
            </label>
            <select
              id="hist-account"
              value={accountFilter}
              onChange={(e) => setAccountFilter(e.target.value)}
              className="mn-select text-sm"
            >
              <option value="">All accounts</option>
              {accounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name} ({a.sender_domain})
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-secondary)]">
          <div className="flex flex-wrap items-center gap-2">
            <span>
              <strong className="text-[var(--text-primary)]">{total}</strong> email attempt
              {total === 1 ? "" : "s"}
              {isTodayView ? " today" : ""}
            </span>
            <button
              type="button"
              onClick={showToday}
              disabled={isTodayView}
              className="min-h-[32px] rounded-md border border-[var(--border-color)] bg-[var(--bg-subtle)] px-2.5 py-1 font-medium text-[var(--text-primary)] hover:opacity-90 disabled:opacity-50"
            >
              Today
            </button>
            <button
              type="button"
              onClick={showAllDates}
              disabled={!dateFrom && !dateTo}
              className="min-h-[32px] rounded-md border border-[var(--border-color)] bg-[var(--bg-subtle)] px-2.5 py-1 font-medium text-[var(--text-primary)] hover:opacity-90 disabled:opacity-50"
            >
              All dates
            </button>
          </div>
          {hasFilters && (
            <button
              type="button"
              onClick={handleClearFilters}
              className="min-h-[32px] rounded-md border border-[var(--border-color)] bg-[var(--bg-subtle)] px-2.5 py-1 font-medium text-[var(--text-primary)] hover:opacity-90"
            >
              Clear filters
            </button>
          )}
        </div>
      </section>

      <QueueStatusBanner refreshKey={queueRefresh} />

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-[var(--danger)] bg-[var(--danger-bg)] p-4 text-sm text-[var(--danger)]"
        >
          {error}
        </div>
      )}

      {notice && (
        <div
          role="status"
          className="rounded-xl border border-[var(--success)] bg-[var(--success-bg)] p-4 text-sm text-[var(--success)]"
        >
          {notice}
        </div>
      )}

      {queuedCount > 0 && (
        <div
          role="status"
          className="flex flex-col gap-3 rounded-xl border border-[var(--warning)] bg-[var(--warning-bg)] p-4 text-sm text-[var(--warning)] sm:flex-row sm:items-center sm:justify-between"
        >
          <div className="space-y-1">
            <p className="font-semibold">
              {queuedCount} email attempt{queuedCount === 1 ? " is" : "s are"} currently in Queued state
              {workerOrRedisDown ? " (Celery Worker or Redis appears offline)" : ""}.
            </p>
            <p className="text-xs opacity-90">
              {workerOrRedisDown
                ? `Redis: ${health?.redis?.detail || "down"} · Worker: ${health?.worker?.detail || "down"}. You can start the Docker worker/Redis services or process queued jobs right now via background fallback.`
                : "If queued jobs remain stuck after a server restart or missed Redis wake-up, click Process queued now."}
            </p>
          </div>
          <button
            type="button"
            disabled={flushingQueued}
            onClick={handleDispatchQueued}
            className="min-h-[40px] shrink-0 rounded-lg bg-[var(--accent)] px-4 py-2 text-xs font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
          >
            {flushingQueued ? "Processing…" : "Process queued now"}
          </button>
        </div>
      )}

      {!loading && jobs.length === 0 ? (
        <div className="rounded-xl border border-dashed border-[var(--border-color)] bg-[var(--bg-surface)] p-8 text-center">
          <h2 className="text-base font-semibold text-[var(--text-primary)]">
            {hasFilters ? "No matching email attempts" : "No email attempts recorded"}
          </h2>
          <p className="mt-1 text-sm text-[var(--text-secondary)]">
            {hasFilters
              ? "Try adjusting or clearing your filters."
              : "Send a test email from SMTP Settings or send an invoice batch from the Dashboard."}
          </p>
          {!hasFilters && (
            <Link
              href="/"
              className="mt-4 inline-flex min-h-[44px] items-center rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] no-underline hover:bg-[var(--accent-hover)]"
            >
              Back to Dashboard
            </Link>
          )}
        </div>
      ) : (
        <div
          tabIndex={0}
          role="region"
          aria-labelledby="history-table-caption"
          className="mn-table-wrapper"
        >
          <table className="mn-table min-w-[980px] text-sm">
            <caption id="history-table-caption" className="visually-hidden">
              Email send history and SMTP responses
            </caption>
            <thead>
              <tr className="text-xs font-semibold uppercase tracking-wide text-[var(--text-secondary)]">
                <th className="w-[3%]">
                  <input
                    type="checkbox"
                    aria-label="Select all resendable emails on this page"
                    checked={allSelected}
                    disabled={resendable.length === 0}
                    onChange={toggleAll}
                    className="h-4 w-4 accent-[var(--accent)]"
                  />
                </th>
                <th className="w-[16%] min-w-[140px]">Recipient</th>
                <th className="w-[13%] min-w-[125px] whitespace-nowrap">Order ID</th>
                <th className="w-[14%] min-w-[125px]">SMTP Account</th>
                <th className="w-[13%] min-w-[120px]">Template / Format</th>
                <th className="w-[11%] min-w-[110px] whitespace-nowrap">Status</th>
                <th className="w-[12%] min-w-[115px]">SMTP Response</th>
                <th className="w-[11%] min-w-[120px] whitespace-nowrap">Timestamp</th>
                <th className="w-[10%] min-w-[115px]">Error / Action</th>
              </tr>
            </thead>
            <tbody>
              {jobs.map((job) => {
                const isCancelled = job.order_status?.toUpperCase() === "CANCELLED";
                const canResend = !job.is_test_email && Boolean(job.order_id) && !isCancelled;

                return (
                  <tr key={job.id}>
                    <td data-label="Select">
                      {isResendable(job) ? (
                        <input
                          type="checkbox"
                          aria-label={`Select ${job.recipient}`}
                          checked={selected.has(job.id)}
                          onChange={() => toggleOne(job.id)}
                          className="h-4 w-4 cursor-pointer accent-[var(--accent)]"
                        />
                      ) : (
                        <span className="text-xs text-[var(--text-secondary)]" title="Test emails and cancelled orders can't be resent">
                          —
                        </span>
                      )}
                    </td>
                    <th scope="row" className="min-w-0 text-[var(--text-primary)]">
                      <TruncatedText text={job.recipient} />
                    </th>
                    <td data-label="Order ID" className="whitespace-nowrap text-[var(--text-secondary)]">
                      {job.is_test_email ? "Test email" : job.order_number || "—"}
                    </td>
                    <td data-label="SMTP Account" className="min-w-0 text-xs text-[var(--text-secondary)]">
                      {job.smtp_account_name ? (
                        <TruncatedText
                          text={`${job.smtp_account_name} (${job.smtp_provider || "smtp"})`}
                        />
                      ) : (
                        "—"
                      )}
                    </td>
                    <td data-label="Template / Format" className="min-w-0 text-xs text-[var(--text-secondary)]">
                      {job.is_test_email ? (
                        "—"
                      ) : job.template_label ? (
                        <TruncatedText
                          text={`${job.template_label}${job.output_format ? ` [${job.output_format}]` : ""}`}
                        />
                      ) : (
                        "—"
                      )}
                    </td>
                    <td data-label="Status" className="whitespace-nowrap">
                      <StatusBadge status={job.state} />
                    </td>
                    <td data-label="SMTP Response" className="min-w-0 text-[var(--text-secondary)]">
                      <TruncatedText
                        text={
                          job.smtp_response ||
                          (job.smtp_code ? String(job.smtp_code) : "—")
                        }
                      />
                    </td>
                    <td data-label="Timestamp" className="whitespace-nowrap text-xs text-[var(--text-secondary)]">
                      {formatDateTime(job.bounced_at || job.completed_at || job.started_at || job.queued_at)}
                    </td>
                    <td data-label="Error / Action" className="min-w-0 space-y-1.5">
                      {job.state === "BOUNCED" ? (
                        <TruncatedText
                          text={[
                            job.bounce_type ? `${job.bounce_type} bounce` : "Bounced",
                            job.bounce_code ? `(${job.bounce_code})` : "",
                            job.bounce_detail || job.error_detail || "",
                          ]
                            .filter(Boolean)
                            .join(" ")}
                          className="text-xs text-[var(--danger)]"
                        />
                      ) : job.error_detail ? (
                        <TruncatedText
                          text={job.error_detail}
                          className="text-xs text-[var(--danger)]"
                        />
                      ) : null}

                      {!job.is_test_email && job.order_id && (
                        <button
                          type="button"
                          disabled={!canResend || resendingId === job.id}
                          onClick={() => handleResend(job)}
                          title={
                            isCancelled
                              ? "Cannot resend cancelled orders"
                              : "Resend same order and invoice through its assigned SMTP"
                          }
                          className="min-h-[30px] rounded-md border border-[var(--border-color)] bg-[var(--bg-surface)] px-2.5 py-1 text-xs font-medium text-[var(--accent)] hover:bg-[var(--bg-subtle)] disabled:cursor-not-allowed disabled:opacity-40"
                        >
                          {resendingId === job.id
                            ? "Resending…"
                            : isCancelled
                            ? "Cancelled"
                            : "Resend"}
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <BulkResendDialog
        open={bulkOpen}
        jobIds={selectedOnPage.map((j) => j.id)}
        accounts={accounts}
        onClose={() => setBulkOpen(false)}
        onDone={(res) => {
          setBulkOpen(false);
          setSelected(new Set());
          const msg = res.already_submitted
            ? "This resend was already queued."
            : `Queued ${res.will_send} email${res.will_send === 1 ? "" : "s"} for resend${res.skipped ? ` (${res.skipped} skipped)` : ""}.`;
          setNotice(msg);
          notifyToast("success", msg);
          setQueueRefresh((n) => n + 1);
          loadHistory();
        }}
      />

      {total > PAGE_SIZE && (
        <Pagination page={page} pageSize={PAGE_SIZE} total={total} onPageChange={setPage} disabled={loading} />
      )}
    </div>
  );
}
