"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { notifyToast } from "@/components/ToastViewport";
import { api } from "@/lib/api";
import { formatMoney } from "@/lib/format";
import type {
  ImportCommitResponse,
  ImportUploadResponse,
  ImportValidateResponse,
  InvoiceTemplate,
  SmtpAccount,
} from "@/lib/types";

const TARGET_FIELDS: {
  key: string;
  label: string;
  required: boolean;
  hint: string;
}[] = [
  { key: "customer_email", label: "Customer email", required: true, hint: "Recipient address (required)" },
  { key: "product_name", label: "Product / item description", required: true, hint: "Line item name or item_description (required)" },
  { key: "quantity", label: "Quantity", required: false, hint: "Defaults to 1 if omitted" },
  { key: "unit_price", label: "Unit price", required: false, hint: "Defaults to 0.00 (or derived from item_amount)" },
  { key: "item_amount", label: "Item amount / line total", required: false, hint: "Line total (optional)" },
  { key: "item_details", label: "Item details", required: false, hint: "Optional line item subtitle/notes" },
  { key: "item_hsn_sac", label: "Item SKU / Code", required: false, hint: "Optional product SKU or service code (item_sku / item_hsn_sac)" },
  { key: "item_tax_rate", label: "Item tax rate", required: false, hint: "Optional item tax rate (e.g. 8.25%)" },
  { key: "customer_name", label: "Customer name", required: false, hint: 'Defaults to "Customer" if omitted' },
  { key: "customer_company", label: "Customer company", required: false, hint: "Optional US company name" },
  { key: "customer_gstin", label: "Customer Tax ID / EIN", required: false, hint: "Optional EIN or tax ID (customer_tax_id)" },
  { key: "customer_phone", label: "Customer phone", required: false, hint: "Optional phone number" },
  { key: "source_order_reference", label: "Source order reference", required: false, hint: "Groups multi-line orders" },
  { key: "invoice_id", label: "External Invoice ID", required: false, hint: "Optional external invoice ID" },
  { key: "order_date", label: "Order date", required: false, hint: "YYYY-MM-DD (optional)" },
  { key: "due_date", label: "Due date", required: false, hint: "Optional due date" },
  { key: "invoice_status", label: "Invoice status", required: false, hint: "Optional status label (e.g. Paid/Due)" },
  { key: "po_number", label: "PO number", required: false, hint: "Optional purchase order ref" },
  { key: "payment_terms", label: "Payment terms", required: false, hint: "Optional terms (e.g. Net 30)" },
  { key: "service_period", label: "Service period", required: false, hint: "Optional billing period" },
  { key: "place_of_supply", label: "State / Region", required: false, hint: "Optional US state (state_of_supply)" },
  { key: "invoice_notes", label: "Invoice notes", required: false, hint: "Optional footer notes" },
  { key: "address", label: "Billing address", required: false, hint: "Printed on invoice (defaults to blank)" },
  { key: "currency", label: "Currency", required: false, hint: "3-letter code (default USD)" },
  { key: "tax_label", label: "Tax label", required: false, hint: 'Defaults to "Tax"' },
  { key: "tax", label: "Tax / tax_total", required: false, hint: "Order-level tax (default 0.00)" },
  { key: "discount", label: "Discount", required: false, hint: "Order-level discount (default 0.00)" },
  { key: "shipping", label: "Shipping", required: false, hint: "Order-level shipping (default 0.00)" },
];

export default function ImportPage() {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadData, setUploadData] = useState<ImportUploadResponse | null>(null);
  const [mapping, setMapping] = useState<Record<string, string | null>>({});

  const [validating, setValidating] = useState(false);
  const [validation, setValidation] = useState<ImportValidateResponse | null>(null);

  const [committing, setCommitting] = useState(false);
  const [commitResult, setCommitResult] = useState<ImportCommitResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [accounts, setAccounts] = useState<SmtpAccount[]>([]);
  const [selectedAccountId, setSelectedAccountId] = useState<string>("");
  const [templates, setTemplates] = useState<InvoiceTemplate[]>([]);
  const [selectedTemplateVerId, setSelectedTemplateVerId] = useState<string>("");
  const [selectedOutputFormat, setSelectedOutputFormat] = useState<string>("");
  const [savingBatchSmtp, setSavingBatchSmtp] = useState(false);

  useEffect(() => {
    Promise.all([api.listSmtpAccounts(), api.getTemplates()])
      .then(([list, tplData]) => {
        setAccounts(list);
        if (list.length === 1) {
          setSelectedAccountId(list[0].id);
        }
        setTemplates(tplData.templates);
        const activeTpl = tplData.templates.find((t) => t.is_active);
        if (activeTpl?.active_version_id) {
          setSelectedTemplateVerId(activeTpl.active_version_id);
        }
      })
      .catch(() => {});
  }, []);

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile) {
      setError("Choose a CSV file before uploading.");
      return;
    }
    if (accounts.length > 0 && !selectedAccountId) {
      setError("Select the Sending SMTP Account (store sender) for this customer list first.");
      return;
    }
    setUploading(true);
    setError(null);
    setValidation(null);
    setCommitResult(null);
    try {
      const res = await api.uploadCsv(selectedFile, {
        smtpAccountId: selectedAccountId || undefined,
        templateVersionId: selectedTemplateVerId || null,
        outputFormat: selectedOutputFormat || null,
        pinTemplate: true,
      });
      setUploadData(res);
      setMapping(res.suggested_mapping);
      notifyToast("success", `Uploaded "${res.filename}" (${res.total_rows} rows).`);
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Could not parse CSV file.";
      setError(errMsg);
      notifyToast("error", errMsg);
    } finally {
      setUploading(false);
    }
  };

  const handleChangeBatchAccount = async (nextId: string) => {
    setSelectedAccountId(nextId);
    if (!uploadData || !nextId) return;
    setSavingBatchSmtp(true);
    try {
      const updated = await api.updateImportBatchSmtpAccount(uploadData.batch_id, nextId);
      setUploadData((prev) =>
        prev
          ? {
              ...prev,
              smtp_account_id: updated.smtp_account_id,
              smtp_account_name: updated.smtp_account_name,
              smtp_sender_email: updated.smtp_sender_email,
            }
          : prev
      );
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update batch SMTP binding.");
    } finally {
      setSavingBatchSmtp(false);
    }
  };

  const handleChangeBatchTemplate = async (nextVerId: string, nextOutputFmt: string) => {
    setSelectedTemplateVerId(nextVerId);
    setSelectedOutputFormat(nextOutputFmt);
    if (!uploadData) return;
    setSavingBatchSmtp(true);
    try {
      const updated = await api.updateImportBatchTemplate(
        uploadData.batch_id,
        nextVerId || null,
        nextOutputFmt || null
      );
      setUploadData((prev) =>
        prev
          ? {
              ...prev,
              template_version_id: updated.template_version_id,
              template_label: updated.template_label,
              output_format: updated.output_format,
              effective_output_format: updated.effective_output_format,
              template_pinned: updated.template_pinned,
            }
          : prev
      );
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update batch template binding.");
    } finally {
      setSavingBatchSmtp(false);
    }
  };

  const handleValidate = async () => {
    if (!uploadData) return;
    setValidating(true);
    setError(null);
    setCommitResult(null);
    try {
      const res = await api.validateImport(uploadData.batch_id, mapping);
      setValidation(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Validation failed.");
    } finally {
      setValidating(false);
    }
  };

  const handleCommit = async () => {
    if (!uploadData || committing) return;
    if (accounts.length > 0 && !selectedAccountId) {
      setError("Select an SMTP account to bind to these imported orders.");
      return;
    }
    setCommitting(true);
    setError(null);
    try {
      const res = await api.commitImport(uploadData.batch_id, {
        smtpAccountId: selectedAccountId || undefined,
        templateVersionId: selectedTemplateVerId || null,
        outputFormat: selectedOutputFormat || null,
        pinTemplate: true,
      });
      setCommitResult(res);
      notifyToast("success", `Imported ${res.created_orders} order${res.created_orders === 1 ? "" : "s"}.`);
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Failed to import orders.";
      setError(errMsg);
      notifyToast("error", errMsg);
    } finally {
      setCommitting(false);
    }
  };

  const sampleRow = uploadData?.sample_rows[0] || {};

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-[var(--text-primary)]">Import CSV</h1>
        <p className="mt-1 text-sm text-[var(--text-secondary)]">
          Upload an order CSV, map columns, inspect validation errors, and create orders.
        </p>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-[var(--danger)] bg-[var(--danger-bg)] p-4 text-sm text-[var(--danger)]"
        >
          {error}
        </div>
      )}

      {commitResult && (
        <div
          role="status"
          className="rounded-xl border border-[var(--success)] bg-[var(--success-bg)] p-4 text-sm text-[var(--success)]"
        >
          <p className="font-semibold">
            Created {commitResult.created_orders} order{commitResult.created_orders === 1 ? "" : "s"} and invoice metadata.
          </p>
          <p className="mt-1 text-xs">
            Bound SMTP: <strong>{commitResult.smtp_account_name || "Default"}</strong> · Invoice
            Template: <strong>{commitResult.template_label || "Blank Details Canvas"}</strong> (
            {commitResult.effective_output_format || "pdf_text"})
          </p>
          <div className="mt-2 flex flex-wrap gap-3">
            <Link href="/orders" className="font-semibold underline">
              Review Orders &amp; Preview Invoices
            </Link>
            <Link href="/" className="font-semibold underline">
              Go to Dashboard to Send
            </Link>
          </div>
        </div>
      )}

      <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
        <div className="mb-5 grid grid-cols-1 gap-4 md:grid-cols-3">
          <div>
            <label
              htmlFor="import-smtp-account"
              className="mb-1 block text-sm font-medium text-[var(--text-primary)]"
            >
              Sending SMTP Account (Store Sender) *
            </label>
            {accounts.length === 0 ? (
              <p className="rounded-lg border border-[var(--warning)] bg-[var(--warning-bg)] p-3 text-xs text-[var(--warning)]">
                No SMTP accounts saved yet.{" "}
                <Link href="/settings" className="font-semibold underline">
                  Add an SMTP account in Settings
                </Link>{" "}
                before importing store lists.
              </p>
            ) : (
              <select
                id="import-smtp-account"
                value={selectedAccountId}
                disabled={savingBatchSmtp || Boolean(commitResult)}
                onChange={(e) => handleChangeBatchAccount(e.target.value)}
                className="mn-select"
              >
                <option value="">— Select store SMTP account —</option>
                {accounts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name} — {a.sender_email} ({a.sender_domain})
                  </option>
                ))}
              </select>
            )}
            <p className="mt-1 text-xs text-[var(--text-secondary)]">
              Batch always sends via its bound SMTP domain.
            </p>
          </div>

          <div>
            <label
              htmlFor="import-invoice-template"
              className="mb-1 block text-sm font-medium text-[var(--text-primary)]"
            >
              Invoice Template
            </label>
            <select
              id="import-invoice-template"
              value={selectedTemplateVerId}
              disabled={savingBatchSmtp || Boolean(commitResult)}
              onChange={(e) => handleChangeBatchTemplate(e.target.value, selectedOutputFormat)}
              className="mn-select"
            >
              <option value="">Blank Details Canvas (Default built-in)</option>
              {templates.map((tpl) =>
                tpl.versions.map((ver) => (
                  <option key={ver.id} value={ver.id}>
                    {tpl.name} — v{ver.version_number} ({ver.template_format}
                    {ver.output_format ? `, ${ver.output_format}` : ""})
                    {tpl.is_active && tpl.active_version_id === ver.id ? " ★ Active" : ""}
                  </option>
                ))
              )}
            </select>
            <p className="mt-1 text-xs text-[var(--text-secondary)]">
              Orders created from this batch inherit this template.
            </p>
          </div>

          <div>
            <label
              htmlFor="import-output-format"
              className="mb-1 block text-sm font-medium text-[var(--text-primary)]"
            >
              Output format
            </label>
            <select
              id="import-output-format"
              value={selectedOutputFormat}
              disabled={savingBatchSmtp || Boolean(commitResult)}
              onChange={(e) => handleChangeBatchTemplate(selectedTemplateVerId, e.target.value)}
              className="mn-select"
            >
              <option value="">Inherit template default</option>
              <option value="pdf_text">pdf_text — Selectable text PDF</option>
              <option value="pdf_image">pdf_image — 200 DPI image-only PDF</option>
            </select>
            <p className="mt-1 text-xs text-[var(--text-secondary)]">
              Overrides template default for every invoice in this batch.
            </p>
          </div>
        </div>

        <h2 className="text-base font-semibold text-[var(--text-primary)]">1. Upload CSV file</h2>
        <form onSubmit={handleUpload} className="mt-4 space-y-4">
          <div>
            <label
              htmlFor="csv-file-input"
              className="mb-1.5 block text-sm font-medium text-[var(--text-primary)]"
            >
              Order CSV file
            </label>
            <input
              id="csv-file-input"
              name="file"
              type="file"
              accept=".csv,text/csv"
              onChange={(e) => setSelectedFile(e.target.files?.[0] || null)}
              className="block w-full rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-2.5 text-sm text-[var(--text-primary)]"
            />
          </div>
          <button
            type="submit"
            disabled={uploading || !selectedFile}
            className="min-h-[44px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {uploading ? "Uploading…" : "Upload & detect columns"}
          </button>
        </form>
      </section>

      {uploadData && (
        <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
          <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h2 className="text-base font-semibold text-[var(--text-primary)]">
                2. Map columns ({uploadData.filename})
              </h2>
              <p className="text-sm text-[var(--text-secondary)]">
                Found {uploadData.total_rows} data rows. Required fields are marked with *.
              </p>
            </div>
          </div>

          <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-2">
            {TARGET_FIELDS.map((field) => {
              const selectedCol = mapping[field.key] || "";
              const previewVal = selectedCol ? sampleRow[selectedCol] : "";
              const isMissing = validation?.missing_required_fields.includes(field.key);
              return (
                <div key={field.key} className="space-y-1">
                  <label
                    htmlFor={`map-${field.key}`}
                    className="block text-sm font-medium text-[var(--text-primary)]"
                  >
                    {field.label} {field.required && <span aria-hidden="true">*</span>}
                  </label>
                  <select
                    id={`map-${field.key}`}
                    value={selectedCol}
                    aria-invalid={isMissing ? "true" : "false"}
                    onChange={(e) =>
                      setMapping((prev) => ({
                        ...prev,
                        [field.key]: e.target.value || null,
                      }))
                    }
                    className={`mn-select ${isMissing ? "user-invalid-fallback" : ""}`}
                  >
                    <option value="">— Not mapped —</option>
                    {uploadData.headers.map((h) => (
                      <option key={h} value={h}>
                        {h}
                      </option>
                    ))}
                  </select>
                  <p className="text-xs text-[var(--text-secondary)]">
                    {isMissing ? (
                      <span className="font-medium text-[var(--danger)]">
                        Please select a CSV column for {field.label}.
                      </span>
                    ) : previewVal ? (
                      <span>Sample: &ldquo;{previewVal}&rdquo;</span>
                    ) : (
                      field.hint
                    )}
                  </p>
                </div>
              );
            })}
          </div>

          <div className="mt-5">
            <button
              type="button"
              disabled={validating || Boolean(commitResult)}
              onClick={handleValidate}
              className="min-h-[44px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-50"
            >
              {validating ? "Validating rows…" : "Validate & preview orders"}
            </button>
          </div>
        </section>
      )}

      {validation && validation.missing_required_fields.length === 0 && (
        <section className="space-y-5 rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h2 className="text-base font-semibold text-[var(--text-primary)]">
                3. Validation &amp; order preview
              </h2>
              <p className="text-sm text-[var(--text-secondary)]">
                {validation.valid_rows} valid row{validation.valid_rows === 1 ? "" : "s"} grouped into{" "}
                {validation.grouped_orders.length} order{validation.grouped_orders.length === 1 ? "" : "s"},{" "}
                {validation.rejected_rows} rejected row{validation.rejected_rows === 1 ? "" : "s"}.
              </p>
            </div>

            <div className="flex flex-wrap gap-2">
              {validation.rejected_rows > 0 && (
                <a
                  href={`/api/imports/${validation.batch_id}/rejected.csv`}
                  className="inline-flex min-h-[44px] items-center rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] no-underline hover:opacity-90"
                >
                  Download rejected rows ({validation.rejected_rows})
                </a>
              )}
              <button
                type="button"
                disabled={committing || validation.grouped_orders.length === 0 || Boolean(commitResult)}
                onClick={handleCommit}
                className="min-h-[44px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-50"
              >
                {committing
                  ? "Importing orders…"
                  : `Import ${validation.grouped_orders.length} valid order${validation.grouped_orders.length === 1 ? "" : "s"}`}
              </button>
            </div>
          </div>

          {(validation.email_corrections?.length ?? 0) > 0 && (
            <div className="rounded-lg border border-[var(--success)] bg-[var(--bg-surface)] p-4">
              <h3 className="text-sm font-semibold text-[var(--success)]">
                Email typos fixed automatically ({validation.email_corrections!.length})
              </h3>
              <ul className="mt-2 max-h-48 space-y-1 overflow-y-auto text-sm text-[var(--text-primary)]">
                {validation.email_corrections!.map((c) => (
                  <li key={c.row_number}>
                    Row {c.row_number}: <span className="line-through opacity-70">{c.original}</span> →{" "}
                    <span className="font-semibold">{c.corrected}</span>
                  </li>
                ))}
              </ul>
              <p className="mt-2 text-xs text-[var(--text-secondary)]">
                Turn this off under Queue → Email typos if you want these rows kept as typed.
              </p>
            </div>
          )}

          {validation.rejected_preview.length > 0 && (
            <div className="rounded-lg border border-[var(--danger)] bg-[var(--danger-bg)] p-4">
              <h3 className="text-sm font-semibold text-[var(--danger)]">
                Rejected rows ({validation.rejected_rows})
              </h3>
              <ul className="mt-2 space-y-2 text-sm text-[var(--text-primary)]">
                {validation.rejected_preview.map((row) => (
                  <li key={row.row_number} className="rounded-md bg-[var(--bg-surface)] p-3">
                    <p className="font-semibold">Row {row.row_number}</p>
                    <ul className="mt-1 list-disc pl-5 text-[var(--danger)]">
                      {row.errors.map((err, i) => (
                        <li key={i}>{err.message}</li>
                      ))}
                    </ul>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {validation.grouped_orders.length > 0 && (
            <div className="space-y-3">
              <h3 className="text-sm font-semibold text-[var(--text-primary)]">
                Grouped orders preview ({validation.grouped_orders.length})
              </h3>
              <div className="space-y-3">
                {validation.grouped_orders.map((grp, idx) => (
                  <div
                    key={idx}
                    className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-4 text-sm"
                  >
                    <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between">
                      <div>
                        <p className="font-semibold text-[var(--text-primary)]">
                          {grp.customer_name} ({grp.customer_email})
                        </p>
                        <p className="text-xs text-[var(--text-secondary)]">
                          Ref: {grp.source_order_reference || "None"} · {grp.items.length} item
                          {grp.items.length === 1 ? "" : "s"}
                        </p>
                      </div>
                      <p className="text-base font-bold text-[var(--text-primary)]">
                        {formatMoney(grp.grand_total, grp.currency)}
                      </p>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
