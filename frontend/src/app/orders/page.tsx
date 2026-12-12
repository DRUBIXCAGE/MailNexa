"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ConfirmSendDialog } from "@/components/ConfirmSendDialog";
import { InvoicePreviewDialog } from "@/components/InvoicePreviewDialog";
import { ManageTab, OrderManageDialog } from "@/components/OrderManageDialog";
import { StatusBadge } from "@/components/StatusBadge";
import { notifyToast } from "@/components/ToastViewport";
import { TruncatedText } from "@/components/TruncatedText";
import { BulkResendDialog } from "@/components/BulkResendDialog";
import { Pagination } from "@/components/Pagination";
import { QueueStatusBanner } from "@/components/QueueStatusBanner";
import { api, PAGE_SIZE } from "@/lib/api";
import { formatMoney, localToday } from "@/lib/format";
import type { DashboardSummary, InvoiceOutputFormat, InvoicePreview, OrderListItem, SmtpAccount } from "@/lib/types";

function isOrderCancelled(order: OrderListItem): boolean {
  return order.order_status.toUpperCase() === "CANCELLED" || order.send_status.toUpperCase() === "CANCELLED";
}

function isOrderPending(order: OrderListItem): boolean {
  return (
    order.order_status.toUpperCase() !== "CANCELLED" &&
    order.send_status.toUpperCase() === "PENDING"
  );
}

function validateInlineEmail(raw: string): string | null {
  const email = raw.trim();
  if (!email) return "Customer email is required.";
  if (!email.includes("@")) return "Email is missing the @ sign.";
  const [local, domain] = email.split("@");
  if (!local) return "Email is missing the name before the @ sign.";
  if (!domain || !domain.includes(".")) {
    return "Email domain must include a dot (for example, name@example.com).";
  }
  return null;
}

export default function OrdersPage() {
  const [orders, setOrders] = useState<OrderListItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [smtpAccounts, setSmtpAccounts] = useState<SmtpAccount[]>([]);
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // View filters
  const [statusFilter, setStatusFilter] = useState("");
  const [search, setSearch] = useState("");
  // Default view: today's orders only (fast); "All dates" clears it.
  const [dateFrom, setDateFrom] = useState(() => localToday());
  const [dateTo, setDateTo] = useState(() => localToday());
  const [accountFilter, setAccountFilter] = useState("");

  // Bulk cancel modal
  const bulkCancelDialogRef = useRef<HTMLDialogElement>(null);
  const [bulkCancelOpen, setBulkCancelOpen] = useState(false);
  const [bulkCancelReason, setBulkCancelReason] = useState("");
  const [bulkCancelling, setBulkCancelling] = useState(false);
  const [bulkCancelError, setBulkCancelError] = useState<string | null>(null);

  // Selection of PENDING orders (default: all pending selected)
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [bulkResendOpen, setBulkResendOpen] = useState(false);
  const [queueRefresh, setQueueRefresh] = useState(0);
  const seenPendingIdsRef = useRef<Set<string>>(new Set());

  // Inline contact editor state
  const [inlineEditId, setInlineEditId] = useState<string | null>(null);
  const [inlineName, setInlineName] = useState("");
  const [inlineEmail, setInlineEmail] = useState("");
  const [inlineError, setInlineError] = useState<string | null>(null);
  const [savingInline, setSavingInline] = useState(false);

  // Preview dialog
  const [preview, setPreview] = useState<InvoicePreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [regeneratingPreview, setRegeneratingPreview] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [togglingPrefId, setTogglingPrefId] = useState<string | null>(null);

  // Order detail / amounts / cancel / new-version / audit dialog
  const [manageOrderId, setManageOrderId] = useState<string | null>(null);
  const [manageTab, setManageTab] = useState<ManageTab>("contact");

  // Batch send dialog
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [idempotencyKey, setIdempotencyKey] = useState("");
  const [sendingBatch, setSendingBatch] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const activeFilters = {
    status: statusFilter || undefined,
    search: search.trim() || undefined,
    date_from: dateFrom || undefined,
    date_to: dateTo || undefined,
    smtp_account_id: accountFilter || undefined,
  };
  const hasFilters = Boolean(statusFilter || search.trim() || dateFrom || dateTo || accountFilter);

  const loadOrders = useCallback(async () => {
    try {
      const [ord, sum, accts] = await Promise.all([
        api.listOrders({ ...activeFilters, limit: PAGE_SIZE, offset: page * PAGE_SIZE }),
        api.getDashboard(),
        api.listSmtpAccounts(),
      ]);
      setOrders(ord.items);
      setTotal(ord.total);
      setSummary(sum);
      setSmtpAccounts(accts);
      setError(null);

      const currentPending = new Set(ord.items.filter(isOrderPending).map((o) => o.id));
      const visibleSelectable = new Set(ord.items.filter((o) => !isOrderCancelled(o)).map((o) => o.id));
      setSelectedIds((prev) => {
        const next = new Set<string>();
        for (const id of currentPending) {
          if (!seenPendingIdsRef.current.has(id) || prev.has(id)) {
            next.add(id);
          }
        }
        // Keep manual selections of non-pending orders (for bulk resend) that are still visible.
        for (const id of prev) {
          if (!currentPending.has(id) && visibleSelectable.has(id)) next.add(id);
        }
        seenPendingIdsRef.current = currentPending;
        return next;
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load orders.");
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [statusFilter, search, dateFrom, dateTo, accountFilter, page]);

  // Any filter change starts again from page 1.
  useEffect(() => {
    setPage(0);
  }, [statusFilter, search, dateFrom, dateTo, accountFilter]);

  useEffect(() => {
    loadOrders();
  }, [loadOrders]);

  useEffect(() => {
    const dlg = bulkCancelDialogRef.current;
    if (!dlg) return;
    if (bulkCancelOpen && !dlg.open) dlg.showModal();
    else if (!bulkCancelOpen && dlg.open) dlg.close();
  }, [bulkCancelOpen]);

  const pendingOrders = useMemo(() => orders.filter(isOrderPending), [orders]);
  const selectedPendingOrders = useMemo(
    () => pendingOrders.filter((o) => selectedIds.has(o.id)),
    [pendingOrders, selectedIds]
  );
  const allPendingSelected =
    pendingOrders.length > 0 && selectedPendingOrders.length === pendingOrders.length;
  // Bulk resend works on any non-cancelled order (sent, failed, queued, invalid, …).
  const selectableOrders = useMemo(() => orders.filter((o) => !isOrderCancelled(o)), [orders]);
  const selectedResendOrders = useMemo(
    () => selectableOrders.filter((o) => selectedIds.has(o.id)),
    [selectableOrders, selectedIds]
  );
  const allSelectableSelected =
    selectableOrders.length > 0 && selectedResendOrders.length === selectableOrders.length;

  const toggleSelectOrder = (orderId: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(orderId)) {
        next.delete(orderId);
      } else {
        next.add(orderId);
      }
      return next;
    });
  };

  const toggleSelectAll = () => {
    if (allSelectableSelected) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(selectableOrders.map((o) => o.id)));
    }
  };

  const startInlineEdit = (order: OrderListItem) => {
    if (!isOrderPending(order)) return;
    setInlineEditId(order.id);
    setInlineName(order.customer_name);
    setInlineEmail(order.customer_email);
    setInlineError(null);
  };

  const cancelInlineEdit = () => {
    setInlineEditId(null);
    setInlineError(null);
  };

  const saveInlineEdit = async (order: OrderListItem) => {
    if (savingInline) return;
    if (!inlineName.trim()) {
      setInlineError("Customer name is required.");
      return;
    }
    const emailErr = validateInlineEmail(inlineEmail);
    if (emailErr) {
      setInlineError(emailErr);
      return;
    }
    setSavingInline(true);
    setInlineError(null);
    try {
      await api.updateOrderContact(order.id, {
        customer_name: inlineName.trim(),
        customer_email: inlineEmail.trim(),
      });
      setInlineEditId(null);
      const okMsg = `Updated contact for ${order.order_number} (kept invoice ${order.invoice_number}).`;
      setNotice(okMsg);
      notifyToast("success", okMsg);
      await loadOrders();
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Could not save contact changes.";
      setInlineError(errMsg);
      notifyToast("error", errMsg);
    } finally {
      setSavingInline(false);
    }
  };

  const handleOpenPreview = async (orderId: string) => {
    setPreviewLoading(true);
    setPreviewError(null);
    setPreview(null);
    try {
      const data = await api.getInvoicePreview(orderId);
      setPreview(data);
    } catch (err) {
      setPreviewError(err instanceof Error ? err.message : "Could not load invoice preview.");
    } finally {
      setPreviewLoading(false);
    }
  };

  const handleRegeneratePreview = async (orderId: string) => {
    setRegeneratingPreview(true);
    setPreviewError(null);
    try {
      const data = await api.regenerateInvoicePreview(orderId);
      setPreview(data);
    } catch (err) {
      setPreviewError(
        err instanceof Error ? err.message : "Could not regenerate preview with active template."
      );
    } finally {
      setRegeneratingPreview(false);
    }
  };

  const handleToggleUseActive = async (order: OrderListItem) => {
    if (togglingPrefId) return;
    setTogglingPrefId(order.id);
    setError(null);
    try {
      const nextVal = !(order.use_active_template ?? true);
      await api.updateOrderRenderPreference(order.id, nextVal);
      const okMsg = `${order.order_number} will ${
        nextVal ? "use the currently active template & format" : "use its originally recorded template"
      } when sent.`;
      setNotice(okMsg);
      notifyToast("success", okMsg);
      await loadOrders();
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Could not update order template setting.";
      setError(errMsg);
      notifyToast("error", errMsg);
    } finally {
      setTogglingPrefId(null);
    }
  };

  const openManage = (orderId: string, tab: ManageTab) => {
    setManageTab(tab);
    setManageOrderId(orderId);
  };

  const openConfirmSend = () => {
    setIdempotencyKey(crypto.randomUUID());
    setSendError(null);
    setConfirmOpen(true);
  };

  const handleConfirmSend = async (
    invoiceOutput?: InvoiceOutputFormat,
    useActiveTemplate?: boolean,
    overrideAuthGate?: boolean
  ) => {
    if (sendingBatch || selectedPendingOrders.length === 0) return;
    setSendingBatch(true);
    setSendError(null);
    try {
      const targetIds = selectedPendingOrders.map((o) => o.id);
      const res = await api.sendBatch(
        idempotencyKey,
        targetIds,
        invoiceOutput,
        useActiveTemplate,
        overrideAuthGate
      );
      setConfirmOpen(false);
      const okMsg = res.already_submitted
        ? `Batch already queued (${res.total_jobs} jobs). Duplicate send blocked.`
        : `Sent/queued ${res.total_jobs} selected invoice${res.total_jobs === 1 ? "" : "s"}. Check Email History for live SMTP responses.`;
      setNotice(okMsg);
      notifyToast("success", okMsg);
      await loadOrders();
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Failed to send invoices.";
      setSendError(errMsg);
      notifyToast("error", errMsg);
    } finally {
      setSendingBatch(false);
    }
  };

  const handleBulkCancel = async (e: React.FormEvent) => {
    e.preventDefault();
    if (bulkCancelling || selectedPendingOrders.length === 0) return;
    if (bulkCancelReason.trim().length < 2) {
      setBulkCancelError("Please enter a short shared reason for cancelling these orders.");
      return;
    }
    setBulkCancelling(true);
    setBulkCancelError(null);
    try {
      const res = await api.bulkCancelOrders(
        selectedPendingOrders.map((o) => o.id),
        bulkCancelReason.trim()
      );
      setBulkCancelOpen(false);
      setBulkCancelReason("");
      const okMsg = `Cancelled ${res.cancelled_count} order${res.cancelled_count === 1 ? "" : "s"}${
        res.skipped_count > 0 ? ` (skipped ${res.skipped_count} non-pending)` : ""
      }. Order and invoice numbers are preserved permanently.`;
      setNotice(okMsg);
      notifyToast("success", okMsg);
      await loadOrders();
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Could not cancel selected orders.";
      setBulkCancelError(errMsg);
      notifyToast("error", errMsg);
    } finally {
      setBulkCancelling(false);
    }
  };

  const handleClearFilters = () => {
    setStatusFilter("");
    setSearch("");
    setDateFrom("");
    setDateTo("");
    setAccountFilter("");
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

  const exportUrl = api.buildOrdersExportUrl(activeFilters);

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-[var(--text-primary)]">Orders</h1>
          <p className="mt-1 text-sm text-[var(--text-secondary)]">
            Edit pending orders inline, bulk cancel wrong orders, filter or export CSV, and send
            selected invoices through each store&apos;s assigned SMTP.
          </p>
        </div>

        <div className="flex flex-wrap gap-2">
          <a
            href={exportUrl}
            className="inline-flex min-h-[44px] items-center justify-center rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] no-underline hover:bg-[var(--bg-subtle)]"
          >
            Export CSV
          </a>
          <Link
            href="/import"
            className="inline-flex min-h-[44px] items-center justify-center rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] no-underline hover:bg-[var(--bg-subtle)]"
          >
            Import CSV
          </Link>
          <button
            type="button"
            disabled={loading || selectedResendOrders.length === 0}
            onClick={() => setBulkResendOpen(true)}
            className="min-h-[44px] rounded-lg border border-[var(--accent)] bg-[var(--bg-surface)] px-4 py-2 text-sm font-semibold text-[var(--accent)] hover:bg-[var(--bg-subtle)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            Bulk resend ({selectedResendOrders.length})
          </button>
          <button
            type="button"
            disabled={loading || selectedPendingOrders.length === 0}
            onClick={() => {
              setBulkCancelReason("");
              setBulkCancelError(null);
              setBulkCancelOpen(true);
            }}
            className="min-h-[44px] rounded-lg border border-[var(--danger)] bg-[var(--bg-surface)] px-4 py-2 text-sm font-medium text-[var(--danger)] hover:bg-[var(--danger-bg)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            Cancel selected ({selectedPendingOrders.length})
          </button>
          <button
            type="button"
            disabled={loading || selectedPendingOrders.length === 0 || !summary?.smtp_configured}
            onClick={openConfirmSend}
            className="min-h-[44px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            Send invoices ({selectedPendingOrders.length})
          </button>
        </div>
      </div>

      {/* Filters bar */}
      <section
        aria-label="Filter orders"
        className="space-y-3 rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-4"
      >
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <div>
            <label htmlFor="ord-status-filter" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Status
            </label>
            <select
              id="ord-status-filter"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="mn-select text-sm"
            >
              <option value="">All statuses</option>
              <option value="PENDING">Pending</option>
              <option value="ACCEPTED">Accepted / Sent</option>
              <option value="BOUNCED">Bounced</option>
              <option value="FAILED">Failed</option>
              <option value="INVALID">Invalid Email</option>
              <option value="CANCELLED">Cancelled</option>
            </select>
          </div>

          <div>
            <label htmlFor="ord-search-filter" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Recipient email / Order ID
            </label>
            <input
              id="ord-search-filter"
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="buyer@example.com"
              className="mn-input text-sm"
            />
          </div>

          <div>
            <label htmlFor="ord-from-filter" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              From date
            </label>
            <input
              id="ord-from-filter"
              type="date"
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              className="mn-input text-sm"
            />
          </div>

          <div>
            <label htmlFor="ord-to-filter" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              To date
            </label>
            <input
              id="ord-to-filter"
              type="date"
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              className="mn-input text-sm"
            />
          </div>

          <div>
            <label htmlFor="ord-smtp-filter" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              SMTP Account / Store
            </label>
            <select
              id="ord-smtp-filter"
              value={accountFilter}
              onChange={(e) => setAccountFilter(e.target.value)}
              className="mn-select text-sm"
            >
              <option value="">All stores / accounts</option>
              {smtpAccounts.map((a) => (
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
              <strong className="text-[var(--text-primary)]">{total}</strong> order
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
          {notice}{" "}
          <Link href="/history" className="font-semibold underline">
            Open Email History
          </Link>
        </div>
      )}

      {pendingOrders.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] px-4 py-3 text-sm">
          <p className="text-[var(--text-secondary)]">
            <strong className="text-[var(--text-primary)]">{selectedPendingOrders.length}</strong>{" "}
            of <strong>{pendingOrders.length}</strong> pending order
            {pendingOrders.length === 1 ? "" : "s"} selected to send
          </p>
          <button
            type="button"
            onClick={toggleSelectAll}
            className="min-h-[36px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3 py-1.5 text-xs font-semibold text-[var(--text-primary)] hover:opacity-90"
          >
            {allPendingSelected ? "Select none" : "Select all pending"}
          </button>
        </div>
      )}

      {!loading && orders.length === 0 ? (
        <div className="rounded-xl border border-dashed border-[var(--border-color)] bg-[var(--bg-surface)] p-8 text-center">
          <h2 className="text-base font-semibold text-[var(--text-primary)]">No orders imported yet</h2>
          <p className="mt-1 text-sm text-[var(--text-secondary)]">
            Upload a CSV of customer orders to generate sequential order IDs and invoice numbers.
          </p>
          <Link
            href="/import"
            className="mt-4 inline-flex min-h-[44px] items-center rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] no-underline hover:bg-[var(--accent-hover)]"
          >
            Go to Import CSV
          </Link>
        </div>
      ) : (
        <div
          tabIndex={0}
          role="region"
          aria-labelledby="orders-table-caption"
          className="mn-table-wrapper"
        >
          <table className="mn-table min-w-[920px] text-sm">
            <caption id="orders-table-caption" className="visually-hidden">
              Imported orders, selection controls, inline editing, and invoice statuses
            </caption>
            <thead>
              <tr className="text-xs font-semibold uppercase tracking-wide text-[var(--text-secondary)]">
                <th className="w-[5%]">
                  <label className="inline-flex cursor-pointer items-center gap-1.5">
                    <input
                      type="checkbox"
                      aria-label="Select all or none orders on this page"
                      checked={allSelectableSelected}
                      disabled={selectableOrders.length === 0}
                      onChange={toggleSelectAll}
                      className="h-4 w-4 accent-[var(--accent)]"
                    />
                  </label>
                </th>
                <th className="w-[14%]">Order ID</th>
                <th className="w-[14%]">Invoice No.</th>
                <th className="w-[22%]">Customer</th>
                <th className="w-[15%]">Product</th>
                <th className="w-[10%]">Total</th>
                <th className="w-[10%]">Status</th>
                <th className="w-[10%]">Actions</th>
              </tr>
            </thead>
            <tbody>
              {orders.map((order) => {
                const pending = isOrderPending(order);
                const cancelled =
                  order.order_status.toUpperCase() === "CANCELLED" ||
                  order.send_status.toUpperCase() === "CANCELLED";
                const isEditingInline = inlineEditId === order.id;

                return (
                  <tr key={order.id}>
                    <td data-label="Select">
                      {!cancelled ? (
                        <input
                          type="checkbox"
                          aria-label={`Select order ${order.order_number}`}
                          checked={selectedIds.has(order.id)}
                          onChange={() => toggleSelectOrder(order.id)}
                          className="h-4 w-4 cursor-pointer accent-[var(--accent)]"
                        />
                      ) : (
                        <span
                          className="text-xs text-[var(--text-secondary)]"
                          title="Cancelled orders can't be selected"
                        >
                          —
                        </span>
                      )}
                    </td>

                    <th scope="row" className="text-[var(--text-primary)]">
                      <button
                        type="button"
                        onClick={() => openManage(order.id, pending ? "contact" : "audit")}
                        className="text-left font-semibold text-[var(--accent)] underline hover:text-[var(--accent-hover)]"
                      >
                        {order.order_number}
                      </button>
                      {order.smtp_account_name && (
                        <TruncatedText
                          text={`${order.smtp_account_name} (${order.smtp_sender_domain || ""})`}
                          className="mt-0.5 text-[11px] font-normal text-[var(--text-secondary)]"
                        />
                      )}
                    </th>

                    <td data-label="Invoice No." className="min-w-0 text-[var(--text-secondary)]">
                      <div>
                        <span>{order.invoice_number || "—"}</span>
                        {(order.invoice_version ?? 1) > 1 && (
                          <span className="ml-1.5 inline-block rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[11px] font-semibold text-[var(--text-primary)]">
                            v{order.invoice_version}
                          </span>
                        )}
                      </div>
                      <TruncatedText
                        text={`${order.effective_template_label || order.recorded_template_label || "Default"} [${order.effective_output_format || order.recorded_output_format || "pdf_text"}]`}
                        className="mt-0.5 text-[11px] text-[var(--text-secondary)]"
                      />
                      {!cancelled && (
                        <label
                          className="mt-1 inline-flex cursor-pointer items-center gap-1.5 text-[11px] text-[var(--text-secondary)]"
                          title={`Recorded/Batch: ${order.recorded_template_label || "Default"} (${order.recorded_output_format || "pdf_text"})`}
                        >
                          <input
                            type="checkbox"
                            disabled={togglingPrefId === order.id}
                            checked={order.use_active_template ?? true}
                            onChange={() => handleToggleUseActive(order)}
                            className="h-3.5 w-3.5 accent-[var(--accent)]"
                          />
                          <span>
                            {order.use_active_template === false
                              ? "Use active template (Batch-bound)"
                              : "Use active template"}
                          </span>
                        </label>
                      )}
                    </td>

                    <td data-label="Customer" className="min-w-0">
                      {isEditingInline ? (
                        <div className="space-y-1.5">
                          <div>
                            <label
                              htmlFor={`inline-name-${order.id}`}
                              className="sr-only"
                            >
                              Customer name
                            </label>
                            <input
                              id={`inline-name-${order.id}`}
                              type="text"
                              value={inlineName}
                              onChange={(e) => setInlineName(e.target.value)}
                              className="mn-input px-2 py-1 text-xs"
                            />
                          </div>
                          <div>
                            <label
                              htmlFor={`inline-email-${order.id}`}
                              className="sr-only"
                            >
                              Customer email
                            </label>
                            <input
                              id={`inline-email-${order.id}`}
                              type="text"
                              value={inlineEmail}
                              onChange={(e) => setInlineEmail(e.target.value)}
                              className="mn-input px-2 py-1 text-xs"
                            />
                          </div>
                          {inlineError && (
                            <p role="alert" className="text-xs text-[var(--danger)]">
                              {inlineError}
                            </p>
                          )}
                          <div className="flex flex-wrap gap-1.5">
                            <button
                              type="button"
                              disabled={savingInline}
                              onClick={() => saveInlineEdit(order)}
                              className="min-h-[30px] rounded bg-[var(--accent)] px-2.5 py-1 text-xs font-semibold text-[var(--accent-text)] disabled:opacity-50"
                            >
                              {savingInline ? "Saving…" : "Save"}
                            </button>
                            <button
                              type="button"
                              disabled={savingInline}
                              onClick={cancelInlineEdit}
                              className="min-h-[30px] rounded border border-[var(--border-color)] bg-[var(--bg-surface)] px-2 py-1 text-xs font-medium text-[var(--text-primary)]"
                            >
                              Cancel
                            </button>
                          </div>
                        </div>
                      ) : (
                        <div className="min-w-0">
                          <TruncatedText
                            text={order.customer_name}
                            className="font-medium text-[var(--text-primary)]"
                          />
                          <TruncatedText
                            text={order.customer_email}
                            className="text-xs text-[var(--text-secondary)]"
                          />
                        </div>
                      )}
                    </td>

                    <td data-label="Product" className="min-w-0">
                      <TruncatedText text={order.product_summary} />
                    </td>

                    <td data-label="Total" className="font-semibold text-[var(--text-primary)]">
                      {formatMoney(order.grand_total, order.currency)}
                    </td>

                    <td data-label="Status">
                      <StatusBadge status={cancelled ? "CANCELLED" : order.send_status} />
                      {cancelled && order.cancel_reason && (
                        <TruncatedText
                          text={order.cancel_reason}
                          className="mt-1 text-[11px] text-[var(--text-secondary)]"
                        />
                      )}
                    </td>

                    <td data-label="Actions">
                      <div className="flex flex-wrap gap-1.5">
                        <button
                          type="button"
                          onClick={() => handleOpenPreview(order.id)}
                          className="min-h-[32px] rounded-md border border-[var(--border-color)] bg-[var(--bg-surface)] px-2 py-1 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
                        >
                          View
                        </button>
                        {!cancelled && (
                          <button
                            type="button"
                            onClick={() => handleRegeneratePreview(order.id)}
                            className="min-h-[32px] rounded-md border border-[var(--border-color)] bg-[var(--bg-subtle)] px-2 py-1 text-xs font-medium text-[var(--accent)] hover:opacity-90"
                            title="Preview using the currently active template and format"
                          >
                            Regen preview
                          </button>
                        )}
                        {pending ? (
                          <>
                            <button
                              type="button"
                              onClick={() => startInlineEdit(order)}
                              className="min-h-[32px] rounded-md border border-[var(--border-color)] bg-[var(--bg-surface)] px-2 py-1 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              onClick={() => openManage(order.id, "amounts")}
                              className="min-h-[32px] rounded-md border border-[var(--border-color)] bg-[var(--bg-surface)] px-2 py-1 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
                            >
                              Amounts
                            </button>
                            <button
                              type="button"
                              onClick={() => openManage(order.id, "cancel")}
                              className="min-h-[32px] rounded-md border border-[var(--border-color)] bg-[var(--bg-surface)] px-2 py-1 text-xs font-medium text-[var(--danger)] hover:bg-[var(--danger-bg)]"
                            >
                              Cancel
                            </button>
                          </>
                        ) : !cancelled ? (
                          <button
                            type="button"
                            onClick={() => openManage(order.id, "version")}
                            className="min-h-[32px] rounded-md border border-[var(--border-color)] bg-[var(--bg-surface)] px-2 py-1 text-xs font-medium text-[var(--accent)] hover:bg-[var(--bg-subtle)]"
                          >
                            New version
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => openManage(order.id, "audit")}
                            className="min-h-[32px] rounded-md border border-[var(--border-color)] bg-[var(--bg-surface)] px-2 py-1 text-xs font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)]"
                          >
                            Log
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <BulkResendDialog
        open={bulkResendOpen}
        orderIds={selectedResendOrders.map((o) => o.id)}
        accounts={smtpAccounts}
        onClose={() => setBulkResendOpen(false)}
        onDone={(res) => {
          setBulkResendOpen(false);
          setSelectedIds(new Set());
          const msg = res.already_submitted
            ? "This resend was already queued."
            : `Queued ${res.will_send} invoice${res.will_send === 1 ? "" : "s"} for resend${res.skipped ? ` (${res.skipped} skipped)` : ""}.`;
          setNotice(msg);
          notifyToast("success", msg);
          setQueueRefresh((n) => n + 1);
          loadOrders();
        }}
      />

      {total > PAGE_SIZE && (
        <Pagination page={page} pageSize={PAGE_SIZE} total={total} onPageChange={setPage} disabled={loading} />
      )}

      <InvoicePreviewDialog
        preview={preview}
        loading={previewLoading}
        regenerating={regeneratingPreview}
        error={previewError}
        onRegeneratePreview={handleRegeneratePreview}
        onClose={() => {
          setPreview(null);
          setPreviewError(null);
          setPreviewLoading(false);
          setRegeneratingPreview(false);
        }}
      />

      <OrderManageDialog
        orderId={manageOrderId}
        initialTab={manageTab}
        smtpAccounts={smtpAccounts}
        onClose={() => setManageOrderId(null)}
        onUpdated={loadOrders}
        onPreviewInvoice={(id) => {
          setManageOrderId(null);
          handleOpenPreview(id);
        }}
      />

      <dialog
        ref={bulkCancelDialogRef}
        aria-labelledby="bulk-cancel-title"
        onCancel={(e) => {
          e.preventDefault();
          if (!bulkCancelling) setBulkCancelOpen(false);
        }}
        className="w-full max-w-md shadow-xl"
      >
        <form onSubmit={handleBulkCancel} className="space-y-4 p-5 sm:p-6">
          <h1 id="bulk-cancel-title" className="text-lg font-semibold text-[var(--text-primary)]">
            Cancel {selectedPendingOrders.length} selected pending order
            {selectedPendingOrders.length === 1 ? "" : "s"}
          </h1>
          <p className="text-xs text-[var(--text-secondary)]">
            Orders and invoices are preserved permanently as CANCELLED, excluded from sending, and
            order/invoice numbers are never recycled. Non-pending orders are skipped safely.
          </p>
          <div>
            <label
              htmlFor="bulk-cancel-reason"
              className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
            >
              Shared cancel reason (required)
            </label>
            <input
              id="bulk-cancel-reason"
              type="text"
              value={bulkCancelReason}
              onChange={(e) => setBulkCancelReason(e.target.value)}
              className="mn-input text-sm"
            />
          </div>
          {bulkCancelError && (
            <p role="alert" className="text-xs text-[var(--danger)]">
              {bulkCancelError}
            </p>
          )}
          <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
            <button
              type="button"
              disabled={bulkCancelling}
              onClick={() => setBulkCancelOpen(false)}
              className="min-h-[40px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-4 py-2 text-sm font-medium text-[var(--text-primary)]"
            >
              Back
            </button>
            <button
              type="submit"
              disabled={bulkCancelling}
              className="min-h-[40px] rounded-lg bg-[var(--danger)] px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
            >
              {bulkCancelling ? "Cancelling…" : `Cancel ${selectedPendingOrders.length} selected`}
            </button>
          </div>
        </form>
      </dialog>

      <ConfirmSendDialog
        open={confirmOpen}
        summary={summary}
        count={selectedPendingOrders.length}
        recipients={selectedPendingOrders}
        submitting={sendingBatch}
        error={sendError}
        onCancel={() => setConfirmOpen(false)}
        onConfirm={handleConfirmSend}
      />
    </div>
  );
}
