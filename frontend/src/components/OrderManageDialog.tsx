"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { StatusBadge } from "./StatusBadge";
import { api } from "@/lib/api";
import { formatDateTime, formatMoney } from "@/lib/format";
import type { BillingProfile, OrderDetail, OrderItemInput, SmtpAccount } from "@/lib/types";

export type ManageTab = "contact" | "amounts" | "cancel" | "version" | "audit";

interface OrderManageDialogProps {
  orderId: string | null;
  initialTab?: ManageTab;
  smtpAccounts?: SmtpAccount[];
  onClose: () => void;
  onUpdated: () => Promise<void> | void;
  onPreviewInvoice?: (orderId: string) => void;
}

function validateEmailSyntax(raw: string): string | null {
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

export function OrderManageDialog({
  orderId,
  initialTab = "contact",
  smtpAccounts = [],
  onClose,
  onUpdated,
  onPreviewInvoice,
}: OrderManageDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const open = Boolean(orderId);

  const [detail, setDetail] = useState<OrderDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<ManageTab>(initialTab);

  // Contact & US Billing form
  const [customerName, setCustomerName] = useState("");
  const [customerEmail, setCustomerEmail] = useState("");
  const [customerAddress, setCustomerAddress] = useState("");
  const [customerCompany, setCustomerCompany] = useState("");
  const [customerPhone, setCustomerPhone] = useState("");
  const [customerTaxId, setCustomerTaxId] = useState("");
  const [poNumber, setPoNumber] = useState("");
  const [paymentTerms, setPaymentTerms] = useState("");
  const [dueDate, setDueDate] = useState("");
  const [taxLabel, setTaxLabel] = useState("Tax");
  const [invoiceNotes, setInvoiceNotes] = useState("");
  const [orderBillingProfileId, setOrderBillingProfileId] = useState("");
  const [billingProfiles, setBillingProfiles] = useState<BillingProfile[]>([]);
  const [contactReason, setContactReason] = useState("");
  const [contactError, setContactError] = useState<string | null>(null);
  const [savingContact, setSavingContact] = useState(false);

  // Amounts / items form
  const [items, setItems] = useState<OrderItemInput[]>([]);
  const [tax, setTax] = useState("0.00");
  const [discount, setDiscount] = useState("0.00");
  const [shipping, setShipping] = useState("0.00");
  const [currency, setCurrency] = useState("USD");
  const [amountsReason, setAmountsReason] = useState("");
  const [amountsError, setAmountsError] = useState<string | null>(null);
  const [savingAmounts, setSavingAmounts] = useState(false);

  // Cancel form
  const [cancelReason, setCancelReason] = useState("");
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);

  // New invoice version (post-send)
  const [versionReason, setVersionReason] = useState("");
  const [versionError, setVersionError] = useState<string | null>(null);
  const [creatingVersion, setCreatingVersion] = useState(false);

  // Assigned SMTP account (editable while PENDING)
  const [selectedSmtpId, setSelectedSmtpId] = useState("");
  const [savingSmtp, setSavingSmtp] = useState(false);

  const [notice, setNotice] = useState<string | null>(null);

  const populateForms = useCallback((d: OrderDetail, preferredTab?: ManageTab) => {
    setCustomerName(d.customer_name);
    setCustomerEmail(d.customer_email);
    setCustomerAddress(d.customer_address || "");
    setCustomerCompany(d.customer_company || "");
    setCustomerPhone(d.customer_phone || "");
    setCustomerTaxId(d.customer_tax_id || "");
    setPoNumber(d.po_number || "");
    setPaymentTerms(d.payment_terms || "");
    setDueDate(d.due_date || "");
    setTaxLabel(d.tax_label || "Tax");
    setInvoiceNotes(d.invoice_notes || "");
    setOrderBillingProfileId(d.billing_profile_id || "");
    setContactReason("");
    setContactError(null);

    setItems(
      d.items.map((it) => ({
        product_name: it.product_name,
        quantity: String(it.quantity),
        unit_price: String(it.unit_price),
      }))
    );
    setTax(String(d.tax));
    setDiscount(String(d.discount));
    setShipping(String(d.shipping));
    setCurrency(d.currency);
    setAmountsReason("");
    setAmountsError(null);

    setCancelReason("");
    setCancelError(null);
    setVersionReason("");
    setVersionError(null);
    setSelectedSmtpId(d.smtp_account_id || "");

    const pending =
      d.send_status.toUpperCase() === "PENDING" && d.order_status.toUpperCase() !== "CANCELLED";
    const cancelled =
      d.order_status.toUpperCase() === "CANCELLED" || d.send_status.toUpperCase() === "CANCELLED";

    if (cancelled) {
      setActiveTab("audit");
    } else if (!pending) {
      setActiveTab(preferredTab === "audit" ? "audit" : "version");
    } else {
      setActiveTab(preferredTab && preferredTab !== "version" ? preferredTab : "contact");
    }
  }, []);

  const fetchDetail = useCallback(
    async (id: string, preferredTab?: ManageTab) => {
      setLoading(true);
      setLoadError(null);
      setNotice(null);
      try {
        const [d, bps] = await Promise.all([
          api.getOrderDetail(id),
          api.listBillingProfiles().catch(() => [] as BillingProfile[]),
        ]);
        setBillingProfiles(bps);
        setDetail(d);
        populateForms(d, preferredTab);
      } catch (err) {
        setLoadError(err instanceof Error ? err.message : "Failed to load order details.");
      } finally {
        setLoading(false);
      }
    },
    [populateForms]
  );

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open) {
      if (!dialog.open) dialog.showModal();
      if (orderId) {
        fetchDetail(orderId, initialTab);
      }
    } else {
      if (dialog.open) dialog.close();
      setDetail(null);
    }
  }, [open, orderId, initialTab, fetchDetail]);

  const isCancelled =
    detail?.order_status.toUpperCase() === "CANCELLED" ||
    detail?.send_status.toUpperCase() === "CANCELLED";
  const isPending = Boolean(detail && !isCancelled && detail.send_status.toUpperCase() === "PENDING");

  const handleSaveContact = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!detail || savingContact || !isPending) return;
    if (!customerName.trim()) {
      setContactError("Customer name is required.");
      return;
    }
    const emailErr = validateEmailSyntax(customerEmail);
    if (emailErr) {
      setContactError(emailErr);
      return;
    }
    setSavingContact(true);
    setContactError(null);
    setNotice(null);
    try {
      const updated = await api.updateOrderContact(detail.id, {
        customer_name: customerName.trim(),
        customer_email: customerEmail.trim(),
        customer_address: customerAddress.trim() || null,
        customer_company: customerCompany.trim() || null,
        customer_phone: customerPhone.trim() || null,
        customer_tax_id: customerTaxId.trim() || null,
        po_number: poNumber.trim() || null,
        payment_terms: paymentTerms.trim() || null,
        due_date: dueDate.trim() || null,
        tax_label: taxLabel.trim() || "Tax",
        invoice_notes: invoiceNotes.trim() || null,
        billing_profile_id: orderBillingProfileId || null,
        reason: contactReason.trim() || null,
      });
      setDetail(updated);
      populateForms(updated, "contact");
      setNotice("Contact updated on the same order and invoice number.");
      await onUpdated();
    } catch (err) {
      setContactError(err instanceof Error ? err.message : "Could not update contact.");
    } finally {
      setSavingContact(false);
    }
  };

  const handleSaveAmounts = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!detail || savingAmounts || !isPending) return;
    if (items.length === 0) {
      setAmountsError("At least one line item is required.");
      return;
    }
    for (let i = 0; i < items.length; i += 1) {
      if (!items[i].product_name.trim()) {
        setAmountsError(`Item ${i + 1} needs a product name.`);
        return;
      }
      const qtyNum = Number(items[i].quantity);
      const priceNum = Number(items[i].unit_price);
      if (!Number.isFinite(qtyNum) || qtyNum <= 0) {
        setAmountsError(`Item ${i + 1} quantity must be greater than zero.`);
        return;
      }
      if (!Number.isFinite(priceNum) || priceNum < 0) {
        setAmountsError(`Item ${i + 1} unit price cannot be negative.`);
        return;
      }
    }
    setSavingAmounts(true);
    setAmountsError(null);
    setNotice(null);
    try {
      const updated = await api.updateOrderAmounts(detail.id, {
        items,
        tax,
        discount,
        shipping,
        currency,
        reason: amountsReason.trim() || null,
      });
      setDetail(updated);
      populateForms(updated, "amounts");
      setNotice(
        `Updated totals server-side and created invoice version v${updated.invoice_version}.`
      );
      await onUpdated();
    } catch (err) {
      setAmountsError(err instanceof Error ? err.message : "Could not update amounts.");
    } finally {
      setSavingAmounts(false);
    }
  };

  const handleCreateNewVersion = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!detail || creatingVersion || isCancelled) return;
    const emailErr = validateEmailSyntax(customerEmail);
    if (emailErr) {
      setVersionError(emailErr);
      return;
    }
    setCreatingVersion(true);
    setVersionError(null);
    setNotice(null);
    try {
      const updated = await api.createNewInvoiceVersion(detail.id, {
        customer_name: customerName.trim(),
        customer_email: customerEmail.trim(),
        customer_address: customerAddress.trim() || null,
        items,
        tax,
        discount,
        shipping,
        currency,
        reason: versionReason.trim() || "Revised invoice version created",
      });
      setDetail(updated);
      populateForms(updated, "contact");
      setNotice(
        `Created invoice version v${updated.invoice_version}. Status is now Pending and ready to preview or send.`
      );
      await onUpdated();
    } catch (err) {
      setVersionError(
        err instanceof Error ? err.message : "Could not create new invoice version."
      );
    } finally {
      setCreatingVersion(false);
    }
  };

  const handleCancelOrder = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!detail || cancelling || !isPending) return;
    if (cancelReason.trim().length < 2) {
      setCancelError("Please enter a short reason for cancelling this order.");
      return;
    }
    setCancelling(true);
    setCancelError(null);
    setNotice(null);
    try {
      const updated = await api.cancelOrder(detail.id, cancelReason.trim());
      setDetail(updated);
      populateForms(updated, "audit");
      setNotice(
        "Order cancelled. The order and invoice record are preserved and excluded from sending."
      );
      await onUpdated();
    } catch (err) {
      setCancelError(err instanceof Error ? err.message : "Could not cancel order.");
    } finally {
      setCancelling(false);
    }
  };

  const handleChangeOrderSmtp = async (nextAcctId: string) => {
    if (!detail || !isPending || !nextAcctId || savingSmtp) return;
    setSavingSmtp(true);
    setContactError(null);
    setNotice(null);
    try {
      const updated = await api.updateOrderSmtpAccount(detail.id, nextAcctId);
      setDetail(updated);
      setSelectedSmtpId(updated.smtp_account_id || "");
      setNotice(
        `Assigned order ${updated.order_number} to SMTP account "${updated.smtp_account_name || nextAcctId}".`
      );
      await onUpdated();
    } catch (err) {
      setContactError(err instanceof Error ? err.message : "Could not change order SMTP account.");
    } finally {
      setSavingSmtp(false);
    }
  };

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="manage-order-title"
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      className="w-full max-w-3xl shadow-xl"
    >
      <div className="p-4 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--border-color)] pb-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1
                id="manage-order-title"
                className="text-lg font-semibold text-[var(--text-primary)]"
              >
                {detail ? `${detail.order_number}` : "Order details"}
              </h1>
              {detail && <StatusBadge status={isCancelled ? "CANCELLED" : detail.send_status} />}
            </div>
            {detail && (
              <p className="mt-1 text-xs text-[var(--text-secondary)]">
                Invoice {detail.invoice_number || "—"} (v{detail.invoice_version}) · Total{" "}
                {formatMoney(detail.grand_total, detail.currency)}
                {detail.smtp_account_name
                  ? ` · Store SMTP: ${detail.smtp_account_name} (${detail.smtp_sender_email})`
                  : ""}
              </p>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {detail && onPreviewInvoice && (
              <button
                type="button"
                onClick={() => onPreviewInvoice(detail.id)}
                className="min-h-[40px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1.5 text-sm font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
              >
                Preview invoice
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              className="min-h-[40px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1.5 text-sm font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
            >
              Close
            </button>
          </div>
        </div>

        {loading && (
          <p className="py-8 text-center text-sm text-[var(--text-secondary)]">
            Loading order details…
          </p>
        )}

        {loadError && (
          <p
            role="alert"
            className="mt-4 rounded-md border border-[var(--danger)] bg-[var(--danger-bg)] p-3 text-sm text-[var(--danger)]"
          >
            {loadError}
          </p>
        )}

        {notice && (
          <p
            role="status"
            className="mt-4 rounded-md border border-[var(--success)] bg-[var(--success-bg)] p-3 text-sm text-[var(--success)]"
          >
            {notice}
          </p>
        )}

        {detail && !loading && (
          <div className="mt-4 space-y-5">
            {isPending && smtpAccounts.length > 0 && (
              <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-xs">
                <label
                  htmlFor="order-detail-smtp"
                  className="mb-1 block font-medium text-[var(--text-secondary)]"
                >
                  Assigned SMTP account (store sender — domain alignment kept on send)
                </label>
                <select
                  id="order-detail-smtp"
                  disabled={savingSmtp}
                  value={selectedSmtpId}
                  onChange={(e) => handleChangeOrderSmtp(e.target.value)}
                  className="mn-select text-sm"
                >
                  <option value="">— Select SMTP account —</option>
                  {smtpAccounts.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.name} — {a.sender_email} ({a.sender_domain})
                    </option>
                  ))}
                </select>
              </div>
            )}
            {isCancelled && (
              <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-sm">
                <p className="font-semibold text-[var(--text-primary)]">
                  Order cancelled {detail.cancelled_at ? `on ${formatDateTime(detail.cancelled_at)}` : ""}
                </p>
                <p className="mt-0.5 text-[var(--text-secondary)]">
                  Reason: {detail.cancel_reason || "No reason recorded."}
                </p>
                <p className="mt-1 text-xs text-[var(--text-secondary)]">
                  This record is kept permanently; its order/invoice numbers are never recycled and it
                  cannot be sent.
                </p>
              </div>
            )}

            {!isPending && !isCancelled && (
              <div className="rounded-lg border border-[var(--warning)] bg-[var(--warning-bg)] p-3 text-sm text-[var(--warning)]">
                Inline editing and cancellation are disabled because this invoice is{" "}
                <strong>{detail.send_status}</strong>. Use{" "}
                <strong>Create new invoice version</strong> to issue a corrected version (v
                {detail.invoice_version + 1}).
              </div>
            )}

            <div className="flex flex-wrap gap-2 border-b border-[var(--border-color)] pb-3">
              {isPending && (
                <>
                  <button
                    type="button"
                    onClick={() => setActiveTab("contact")}
                    className={`min-h-[38px] rounded-lg px-3 py-1.5 text-sm font-medium ${
                      activeTab === "contact"
                        ? "bg-[var(--accent)] text-[var(--accent-text)]"
                        : "border border-[var(--border-color)] text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
                    }`}
                  >
                    Edit contact &amp; billing
                  </button>
                  <button
                    type="button"
                    onClick={() => setActiveTab("amounts")}
                    className={`min-h-[38px] rounded-lg px-3 py-1.5 text-sm font-medium ${
                      activeTab === "amounts"
                        ? "bg-[var(--accent)] text-[var(--accent-text)]"
                        : "border border-[var(--border-color)] text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
                    }`}
                  >
                    Edit items / totals
                  </button>
                  <button
                    type="button"
                    onClick={() => setActiveTab("cancel")}
                    className={`min-h-[38px] rounded-lg px-3 py-1.5 text-sm font-medium ${
                      activeTab === "cancel"
                        ? "bg-[var(--danger)] text-white"
                        : "border border-[var(--border-color)] text-[var(--danger)] hover:bg-[var(--danger-bg)]"
                    }`}
                  >
                    Cancel order
                  </button>
                </>
              )}

              {!isPending && !isCancelled && (
                <button
                  type="button"
                  onClick={() => setActiveTab("version")}
                  className={`min-h-[38px] rounded-lg px-3 py-1.5 text-sm font-medium ${
                    activeTab === "version"
                      ? "bg-[var(--accent)] text-[var(--accent-text)]"
                      : "border border-[var(--border-color)] text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
                  }`}
                >
                  Create new invoice version
                </button>
              )}

              <button
                type="button"
                onClick={() => setActiveTab("audit")}
                className={`min-h-[38px] rounded-lg px-3 py-1.5 text-sm font-medium ${
                  activeTab === "audit"
                    ? "bg-[var(--accent)] text-[var(--accent-text)]"
                    : "border border-[var(--border-color)] text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
                }`}
              >
                Audit log ({detail.audit_logs.length})
              </button>
            </div>

            {activeTab === "contact" && isPending && (
              <form onSubmit={handleSaveContact} className="space-y-4">
                <p className="text-xs text-[var(--text-secondary)]">
                  Fixes customer contact details while keeping the exact same Order ID (
                  {detail.order_number}) and Invoice number ({detail.invoice_number}).
                </p>
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <div>
                    <label
                      htmlFor="edit-customer-name"
                      className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                    >
                      Customer name
                    </label>
                    <input
                      id="edit-customer-name"
                      type="text"
                      value={customerName}
                      onChange={(e) => setCustomerName(e.target.value)}
                      className="mn-input text-sm"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="edit-customer-email"
                      className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                    >
                      Customer email
                    </label>
                    <input
                      id="edit-customer-email"
                      type="text"
                      value={customerEmail}
                      onChange={(e) => setCustomerEmail(e.target.value)}
                      className="mn-input text-sm"
                    />
                  </div>
                </div>
                <div>
                  <label
                    htmlFor="edit-customer-address"
                    className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Billing address (optional)
                  </label>
                  <textarea
                    id="edit-customer-address"
                    rows={2}
                    value={customerAddress}
                    onChange={(e) => setCustomerAddress(e.target.value)}
                    className="mn-textarea text-sm"
                  />
                </div>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div>
                    <label
                      htmlFor="edit-customer-company"
                      className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                    >
                      Company (optional)
                    </label>
                    <input
                      id="edit-customer-company"
                      type="text"
                      value={customerCompany}
                      onChange={(e) => setCustomerCompany(e.target.value)}
                      className="mn-input text-sm"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="edit-customer-phone"
                      className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                    >
                      Phone (optional)
                    </label>
                    <input
                      id="edit-customer-phone"
                      type="text"
                      value={customerPhone}
                      onChange={(e) => setCustomerPhone(e.target.value)}
                      className="mn-input text-sm"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="edit-customer-tax-id"
                      className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                    >
                      Customer Tax ID / EIN (optional)
                    </label>
                    <input
                      id="edit-customer-tax-id"
                      type="text"
                      value={customerTaxId}
                      onChange={(e) => setCustomerTaxId(e.target.value)}
                      className="mn-input text-sm"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="edit-po-number"
                      className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                    >
                      PO Number (optional)
                    </label>
                    <input
                      id="edit-po-number"
                      type="text"
                      value={poNumber}
                      onChange={(e) => setPoNumber(e.target.value)}
                      className="mn-input text-sm"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="edit-payment-terms"
                      className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                    >
                      Payment terms (e.g. Net 30)
                    </label>
                    <input
                      id="edit-payment-terms"
                      type="text"
                      value={paymentTerms}
                      onChange={(e) => setPaymentTerms(e.target.value)}
                      className="mn-input text-sm"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="edit-due-date"
                      className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                    >
                      Due date (optional)
                    </label>
                    <input
                      id="edit-due-date"
                      type="text"
                      value={dueDate}
                      onChange={(e) => setDueDate(e.target.value)}
                      className="mn-input text-sm"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="edit-tax-label"
                      className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                    >
                      Tax label
                    </label>
                    <input
                      id="edit-tax-label"
                      type="text"
                      value={taxLabel}
                      onChange={(e) => setTaxLabel(e.target.value)}
                      placeholder="Sales Tax"
                      className="mn-input text-sm"
                    />
                  </div>
                  {billingProfiles.length > 0 && (
                    <div>
                      <label
                        htmlFor="edit-order-bp"
                        className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                      >
                        US Billing Profile override
                      </label>
                      <select
                        id="edit-order-bp"
                        value={orderBillingProfileId}
                        onChange={(e) => setOrderBillingProfileId(e.target.value)}
                        className="mn-select text-sm"
                      >
                        <option value="">Inherit from SMTP account / default</option>
                        {billingProfiles.map((bp) => (
                          <option key={bp.id} value={bp.id}>
                            {bp.profile_name}
                          </option>
                        ))}
                      </select>
                    </div>
                  )}
                </div>
                <div>
                  <label
                    htmlFor="edit-invoice-notes"
                    className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Invoice notes (optional)
                  </label>
                  <textarea
                    id="edit-invoice-notes"
                    rows={2}
                    value={invoiceNotes}
                    onChange={(e) => setInvoiceNotes(e.target.value)}
                    className="mn-textarea text-sm"
                  />
                </div>
                <div>
                  <label
                    htmlFor="edit-contact-reason"
                    className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Change note (optional, recorded in audit log)
                  </label>
                  <input
                    id="edit-contact-reason"
                    type="text"
                    value={contactReason}
                    onChange={(e) => setContactReason(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>
                {contactError && (
                  <p role="alert" className="text-sm text-[var(--danger)]">
                    {contactError}
                  </p>
                )}
                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={savingContact}
                    className="min-h-[42px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
                  >
                    {savingContact ? "Saving…" : "Save contact (keep invoice no.)"}
                  </button>
                </div>
              </form>
            )}

            {activeTab === "amounts" && isPending && (
              <form onSubmit={handleSaveAmounts} className="space-y-4">
                <p className="text-xs text-[var(--text-secondary)]">
                  Editing line items, tax, discount, or shipping recalculates totals server-side and
                  creates <strong>invoice version v{detail.invoice_version + 1}</strong>.
                </p>

                <div className="space-y-3">
                  {items.map((item, idx) => (
                    <div
                      key={idx}
                      className="grid grid-cols-1 gap-2 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 sm:grid-cols-12"
                    >
                      <div className="sm:col-span-5">
                        <label className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                          Product name
                        </label>
                        <input
                          type="text"
                          value={item.product_name}
                          onChange={(e) => {
                            const next = [...items];
                            next[idx] = { ...next[idx], product_name: e.target.value };
                            setItems(next);
                          }}
                          className="mn-input text-sm"
                        />
                      </div>
                      <div className="sm:col-span-3">
                        <label className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                          Quantity
                        </label>
                        <input
                          type="number"
                          step="any"
                          min="0.0001"
                          value={item.quantity}
                          onChange={(e) => {
                            const next = [...items];
                            next[idx] = { ...next[idx], quantity: e.target.value };
                            setItems(next);
                          }}
                          className="mn-input text-sm"
                        />
                      </div>
                      <div className="sm:col-span-3">
                        <label className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                          Unit price
                        </label>
                        <input
                          type="number"
                          step="0.01"
                          min="0"
                          value={item.unit_price}
                          onChange={(e) => {
                            const next = [...items];
                            next[idx] = { ...next[idx], unit_price: e.target.value };
                            setItems(next);
                          }}
                          className="mn-input text-sm"
                        />
                      </div>
                      <div className="flex items-end sm:col-span-1">
                        <button
                          type="button"
                          disabled={items.length <= 1}
                          onClick={() => setItems(items.filter((_, i) => i !== idx))}
                          className="min-h-[38px] w-full rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-2 text-xs text-[var(--danger)] hover:bg-[var(--danger-bg)] disabled:opacity-40"
                          title="Remove item"
                        >
                          Remove
                        </button>
                      </div>
                    </div>
                  ))}
                  <button
                    type="button"
                    onClick={() =>
                      setItems([...items, { product_name: "", quantity: "1", unit_price: "0.00" }])
                    }
                    className="min-h-[38px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
                  >
                    + Add line item
                  </button>
                </div>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
                  <div>
                    <label className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                      Currency
                    </label>
                    <input
                      type="text"
                      value={currency}
                      onChange={(e) => setCurrency(e.target.value.toUpperCase())}
                      className="mn-input text-sm"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                      Tax
                    </label>
                    <input
                      type="number"
                      step="0.01"
                      min="0"
                      value={tax}
                      onChange={(e) => setTax(e.target.value)}
                      className="mn-input text-sm"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                      Discount
                    </label>
                    <input
                      type="number"
                      step="0.01"
                      min="0"
                      value={discount}
                      onChange={(e) => setDiscount(e.target.value)}
                      className="mn-input text-sm"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                      Shipping
                    </label>
                    <input
                      type="number"
                      step="0.01"
                      min="0"
                      value={shipping}
                      onChange={(e) => setShipping(e.target.value)}
                      className="mn-input text-sm"
                    />
                  </div>
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                    Reason for amount change (optional)
                  </label>
                  <input
                    type="text"
                    value={amountsReason}
                    onChange={(e) => setAmountsReason(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>

                {amountsError && (
                  <p role="alert" className="text-sm text-[var(--danger)]">
                    {amountsError}
                  </p>
                )}

                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={savingAmounts}
                    className="min-h-[42px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
                  >
                    {savingAmounts
                      ? "Saving…"
                      : `Save & create invoice v${detail.invoice_version + 1}`}
                  </button>
                </div>
              </form>
            )}

            {activeTab === "cancel" && isPending && (
              <form onSubmit={handleCancelOrder} className="space-y-4">
                <div className="rounded-lg border border-[var(--danger)] bg-[var(--danger-bg)] p-3 text-sm text-[var(--danger)]">
                  Cancelling keeps {detail.order_number} and {detail.invoice_number} in your records,
                  marks them CANCELLED, excludes them from future sends, and never reuses their
                  numbers.
                </div>
                <div>
                  <label
                    htmlFor="cancel-reason-input"
                    className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Cancel reason (required)
                  </label>
                  <input
                    id="cancel-reason-input"
                    type="text"
                    value={cancelReason}
                    onChange={(e) => setCancelReason(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>
                {cancelError && (
                  <p role="alert" className="text-sm text-[var(--danger)]">
                    {cancelError}
                  </p>
                )}
                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={cancelling}
                    className="min-h-[42px] rounded-lg bg-[var(--danger)] px-4 py-2 text-sm font-semibold text-white hover:opacity-90 disabled:opacity-50"
                  >
                    {cancelling ? "Cancelling…" : "Confirm cancel order"}
                  </button>
                </div>
              </form>
            )}

            {activeTab === "version" && !isPending && !isCancelled && (
              <form onSubmit={handleCreateNewVersion} className="space-y-4">
                <p className="text-xs text-[var(--text-secondary)]">
                  Creates invoice <strong>v{detail.invoice_version + 1}</strong> under{" "}
                  {detail.invoice_number} and sets send status back to <strong>Pending</strong> so
                  you can preview and send the updated invoice.
                </p>
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <div>
                    <label className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                      Customer name
                    </label>
                    <input
                      type="text"
                      value={customerName}
                      onChange={(e) => setCustomerName(e.target.value)}
                      className="mn-input text-sm"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                      Customer email
                    </label>
                    <input
                      type="text"
                      value={customerEmail}
                      onChange={(e) => setCustomerEmail(e.target.value)}
                      className="mn-input text-sm"
                    />
                  </div>
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                    Reason for new invoice version
                  </label>
                  <input
                    type="text"
                    value={versionReason}
                    onChange={(e) => setVersionReason(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>
                {versionError && (
                  <p role="alert" className="text-sm text-[var(--danger)]">
                    {versionError}
                  </p>
                )}
                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={creatingVersion}
                    className="min-h-[42px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
                  >
                    {creatingVersion
                      ? "Creating…"
                      : `Create invoice v${detail.invoice_version + 1}`}
                  </button>
                </div>
              </form>
            )}

            {activeTab === "audit" && (
              <div className="space-y-2">
                {detail.audit_logs.length === 0 ? (
                  <p className="rounded-lg border border-dashed border-[var(--border-color)] p-4 text-center text-xs text-[var(--text-secondary)]">
                    No edits, cancellations, or invoice version changes recorded for this order yet.
                  </p>
                ) : (
                  <ul className="max-h-72 space-y-2 overflow-y-auto">
                    {detail.audit_logs.map((log) => (
                      <li
                        key={log.id}
                        className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-semibold text-[var(--text-primary)]">
                            {log.action} · {log.field_name}
                          </span>
                          <span className="text-[var(--text-secondary)]">
                            {formatDateTime(log.created_at)}
                          </span>
                        </div>
                        <p className="mt-1 break-words text-[var(--text-secondary)]">
                          <span className="line-through">{log.old_value || "—"}</span> →{" "}
                          <span className="font-medium text-[var(--text-primary)]">
                            {log.new_value || "—"}
                          </span>
                        </p>
                        {log.reason && (
                          <p className="mt-1 text-[var(--text-secondary)]">Reason: {log.reason}</p>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </dialog>
  );
}
