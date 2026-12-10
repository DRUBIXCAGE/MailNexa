"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AutomationSubnav } from "@/components/AutomationSubnav";
import { StatusBadge } from "@/components/StatusBadge";
import { notifyToast } from "@/components/ToastViewport";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type {
  DynamicFieldDef,
  InvoiceOutputFormat,
  InvoiceTemplate,
  ItemsRegionConfig,
  TemplateFieldMapping,
  TemplateFont,
  TemplateVersion,
} from "@/lib/types";

const BUILTIN_FONTS = [
  "Helvetica",
  "Helvetica-Bold",
  "Helvetica-Oblique",
  "Times-Roman",
  "Times-Bold",
  "Courier",
  "Courier-Bold",
];

const HTML_TOKEN_HINT =
  "{{order_id}}, {{invoice_number}}, {{invoice_id}}, {{invoice_date}}, {{due_date}}, {{invoice_status}}, {{customer_name}}, {{customer_company}}, {{customer_tax_id}}, {{customer_phone}}, {{customer_email}}, {{customer_address}}, {{business_name}}, {{business_email}}, {{business_phone}}, {{business_address}}, {{business_tax_id}}, {{bank_name}}, {{bank_account_number}}, {{routing_number}}, {{swift_code}}, {{payment_link}}, {{payment_method}}, {{payment_instructions}}, {{po_number}}, {{payment_terms}}, {{service_period}}, {{state_of_supply}}, {{invoice_notes}}, {{tax_label}}, {{subtotal}}, {{tax}}, {{discount}}, {{shipping}}, {{grand_total}}, {{amount_in_words}} | Repeatable row (<tr data-mailnexa-row>): {{item_index}}, {{item_name}} / {{item_description}}, {{item_details}}, {{item_sku}}, {{item_tax_rate}}, {{item_qty}} / {{item_quantity}}, {{item_unit_price}}, {{item_total}} / {{item_amount}} | Optional collapse: add data-mailnexa-optional to any element to hide it when all tokens inside are empty.";

function detectHtmlTemplateWarnings(htmlText: string): string[] {
  const tokens = new Set(Array.from(htmlText.matchAll(/\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}/g)).map((m) => m[1]));
  const warnings: string[] = [];
  if (!tokens.has("order_id") && !tokens.has("order_number")) {
    warnings.push("{{order_id}} / {{order_number}} not found — order ID will not appear on the invoice.");
  }
  if (!tokens.has("invoice_number")) {
    warnings.push("{{invoice_number}} not found — invoice number will not appear on the invoice.");
  }
  if (!tokens.has("customer_name")) {
    warnings.push("{{customer_name}} not found — customer name will not appear on the invoice.");
  }
  if (!tokens.has("grand_total")) {
    warnings.push("{{grand_total}} not found — this value will not appear on the invoice.");
  }
  if (!/\bdata-mailnexa-row\b/i.test(htmlText)) {
    warnings.push(
      "Repeatable line-item block (<tr data-mailnexa-row>) not found — invoice will render without a line-item loop."
    );
  }
  return warnings;
}

export default function TemplatesPage() {
  const [templates, setTemplates] = useState<InvoiceTemplate[]>([]);
  const [fonts, setFonts] = useState<TemplateFont[]>([]);
  const [availableFields, setAvailableFields] = useState<DynamicFieldDef[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Upload new template
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [newOutputFormat, setNewOutputFormat] = useState<"" | InvoiceOutputFormat>("");
  const [newFile, setNewFile] = useState<File | null>(null);
  const [uploadWarnings, setUploadWarnings] = useState<string[]>([]);
  const [uploading, setUploading] = useState(false);

  // Font upload
  const [fontName, setFontName] = useState("");
  const [fontFile, setFontFile] = useState<File | null>(null);
  const [uploadingFont, setUploadingFont] = useState(false);

  // Active editor state
  const [selectedTemplateId, setSelectedTemplateId] = useState<string>("");
  const [selectedVersionId, setSelectedVersionId] = useState<string>("");
  const [draftOutputFormat, setDraftOutputFormat] = useState<"" | InvoiceOutputFormat>("");
  const [draftHtmlContent, setDraftHtmlContent] = useState<string>("");
  const [draftMappings, setDraftMappings] = useState<TemplateFieldMapping[]>([]);
  const [draftRegion, setDraftRegion] = useState<ItemsRegionConfig>({
    y_start: 270,
    row_height: 22,
    max_rows: 10,
    overflow_to_continuation: true,
  });
  const [selectedFieldIdx, setSelectedFieldIdx] = useState<number | null>(null);
  const [savingVersion, setSavingVersion] = useState(false);
  const [activating, setActivating] = useState(false);

  // Email body & global INVOICE_OUTPUT state
  const [defaultOutput, setDefaultOutput] = useState<InvoiceOutputFormat>("pdf_text");
  const [customSubject, setCustomSubject] = useState("");
  const [customEmailHtml, setCustomEmailHtml] = useState("");
  const [embedInvoiceImage, setEmbedInvoiceImage] = useState(false);
  const [emailWarnings, setEmailWarnings] = useState<string[]>([]);
  const [savingEmailSettings, setSavingEmailSettings] = useState(false);

  const canvasRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{
    idx: number;
    startClientX: number;
    startClientY: number;
    origX: number;
    origY: number;
  } | null>(null);

  const loadVersionEditorState = useCallback(async (ver: TemplateVersion) => {
    setSelectedVersionId(ver.id);
    setDraftOutputFormat(ver.output_format || "");
    setDraftMappings(ver.field_mappings);
    setDraftRegion({
      y_start: Number(ver.items_region_json?.y_start ?? 270),
      row_height: Number(ver.items_region_json?.row_height ?? 22),
      max_rows: Number(ver.items_region_json?.max_rows ?? 10),
      overflow_to_continuation: Boolean(ver.items_region_json?.overflow_to_continuation ?? true),
    });
    setSelectedFieldIdx(null);
    if (ver.template_format === "html") {
      try {
        const html = await api.getTemplateHtml(ver.id);
        setDraftHtmlContent(html);
      } catch {
        setDraftHtmlContent("");
      }
    } else {
      setDraftHtmlContent("");
    }
  }, []);

  const loadData = useCallback(
    async (keepSelection = true) => {
      try {
        const data = await api.getTemplates();
        setTemplates(data.templates);
        setFonts(data.fonts);
        setAvailableFields(data.available_fields);

        setDefaultOutput(data.email_settings.default_invoice_output || "pdf_text");
        setCustomSubject(data.email_settings.custom_email_subject || "");
        setCustomEmailHtml(data.email_settings.custom_email_html || "");
        setEmbedInvoiceImage(Boolean(data.email_settings.embed_invoice_image));
        setEmailWarnings(data.email_settings.warnings || []);

        if (data.templates.length > 0 && (!keepSelection || !selectedTemplateId)) {
          const active = data.templates.find((t) => t.is_active) || data.templates[0];
          setSelectedTemplateId(active.id);
          const ver =
            active.versions.find((v) => v.id === active.active_version_id) || active.versions[0];
          if (ver) {
            await loadVersionEditorState(ver);
          }
        }
        setError(null);
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Failed to load templates.";
        setError(msg);
        notifyToast("error", msg);
      } finally {
        setLoading(false);
      }
    },
    [selectedTemplateId, loadVersionEditorState]
  );

  useEffect(() => {
    loadData(false);
  }, [loadData]);

  const currentTemplate = templates.find((t) => t.id === selectedTemplateId) || null;
  const currentVersion: TemplateVersion | null =
    currentTemplate?.versions.find((v) => v.id === selectedVersionId) ||
    currentTemplate?.versions[0] ||
    null;
  const anyCustomActive = templates.some((t) => t.is_active);

  const selectTemplate = (tpl: InvoiceTemplate) => {
    setSelectedTemplateId(tpl.id);
    const ver = tpl.versions.find((v) => v.id === tpl.active_version_id) || tpl.versions[0];
    if (ver) void loadVersionEditorState(ver);
  };

  const handleSelectTemplateFile = async (file: File | null) => {
    setNewFile(file);
    if (!file) {
      setUploadWarnings([]);
      return;
    }
    const low = file.name.toLowerCase();
    if (low.endsWith(".html") || low.endsWith(".htm") || file.type.includes("html")) {
      try {
        const text = await file.text();
        setUploadWarnings(detectHtmlTemplateWarnings(text));
      } catch {
        setUploadWarnings([]);
      }
    } else {
      setUploadWarnings([]);
    }
  };

  const handleUploadTemplate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim() || !newFile || uploading) return;
    setUploading(true);
    setError(null);
    setNotice(null);
    try {
      const created = await api.createTemplate({
        name: newName.trim(),
        description: newDesc.trim(),
        output_format: newOutputFormat || undefined,
        file: newFile,
      });
      const srvWarnings =
        created.warnings || created.versions?.[0]?.validation_warnings || [];
      setNewName("");
      setNewDesc("");
      setNewFile(null);
      setNewOutputFormat("");
      setUploadWarnings(srvWarnings);
      await loadData(false);
      selectTemplate(created);
      const okMsg = `Uploaded "${created.name}" (v1) to permanent template storage.`;
      setNotice(okMsg);
      notifyToast("success", okMsg);
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Failed to upload template.";
      setError(errMsg);
      notifyToast("error", errMsg);
    } finally {
      setUploading(false);
    }
  };

  const handleUploadFont = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!fontName.trim() || !fontFile || uploadingFont) return;
    setUploadingFont(true);
    setError(null);
    setNotice(null);
    try {
      const created = await api.uploadTemplateFont(fontName.trim(), fontFile);
      setFontName("");
      setFontFile(null);
      await loadData(true);
      const okMsg = `Registered font "${created.name}" (${created.family_key}).`;
      setNotice(okMsg);
      notifyToast("success", okMsg);
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Failed to upload font.";
      setError(errMsg);
      notifyToast("error", errMsg);
    } finally {
      setUploadingFont(false);
    }
  };

  const handleSaveNewVersion = async () => {
    if (!currentTemplate || !currentVersion || savingVersion) return;
    setSavingVersion(true);
    setError(null);
    setNotice(null);
    try {
      const createdVer = await api.saveTemplateVersion(currentTemplate.id, {
        items_region: draftRegion,
        field_mappings: draftMappings,
        output_format: draftOutputFormat || null,
        html_content: currentVersion.template_format === "html" ? draftHtmlContent : null,
      });
      await loadData(true);
      await loadVersionEditorState(createdVer);
      const okMsg = `Saved Version ${createdVer.version_number} for "${currentTemplate.name}".`;
      setNotice(okMsg);
      notifyToast("success", okMsg);
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Failed to save new template version.";
      setError(errMsg);
      notifyToast("error", errMsg);
    } finally {
      setSavingVersion(false);
    }
  };

  const handleActivate = async () => {
    if (!currentTemplate || !currentVersion || activating) return;
    setActivating(true);
    setError(null);
    setNotice(null);
    try {
      await api.activateTemplate(currentTemplate.id, currentVersion.id);
      await loadData(true);
      const okMsg = `Activated "${currentTemplate.name}" v${currentVersion.version_number} for future invoice PDFs.`;
      setNotice(okMsg);
      notifyToast("success", okMsg);
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Failed to activate template.";
      setError(errMsg);
      notifyToast("error", errMsg);
    } finally {
      setActivating(false);
    }
  };

  const handleUseBuiltInDefault = async () => {
    setActivating(true);
    setError(null);
    setNotice(null);
    try {
      await api.deactivateTemplates();
      await loadData(true);
      const okMsg = "Switched to Default (Blank Details Canvas) template.";
      setNotice(okMsg);
      notifyToast("success", okMsg);
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Failed to switch to default template.";
      setError(errMsg);
      notifyToast("error", errMsg);
    } finally {
      setActivating(false);
    }
  };

  const handleSaveEmailBodySettings = async (e: React.FormEvent) => {
    e.preventDefault();
    if (savingEmailSettings) return;
    setSavingEmailSettings(true);
    setError(null);
    setNotice(null);
    try {
      const saved = await api.saveEmailBodySettings({
        default_invoice_output: defaultOutput,
        custom_email_subject: customSubject.trim() || null,
        custom_email_html: customEmailHtml.trim() ? customEmailHtml : null,
        embed_invoice_image: embedInvoiceImage,
      });
      setEmailWarnings(saved.warnings || []);
      const okMsg = "Saved invoice output default and custom email body settings.";
      setNotice(okMsg);
      notifyToast("success", okMsg);
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Failed to save email body settings.";
      setError(errMsg);
      notifyToast("error", errMsg);
    } finally {
      setSavingEmailSettings(false);
    }
  };

  const handleUploadEmailHtmlFile = async (file: File | null) => {
    if (!file) return;
    setError(null);
    setNotice(null);
    try {
      const saved = await api.uploadEmailBodyHtml(file);
      setCustomEmailHtml(saved.custom_email_html || "");
      setEmailWarnings(saved.warnings || []);
      const okMsg = `Loaded custom email HTML from "${file.name}".`;
      setNotice(okMsg);
      notifyToast("success", okMsg);
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Failed to upload HTML email body.";
      setError(errMsg);
      notifyToast("error", errMsg);
    }
  };

  const handleAddField = (def: DynamicFieldDef) => {
    setDraftMappings((prev) => [
      ...prev,
      {
        field_key: def.key,
        label: def.label,
        x: 60,
        y: def.is_item_column ? draftRegion.y_start : 120,
        width: 150,
        height: 18,
        font_family: "Helvetica",
        font_size: 10,
        color_hex: "#0F172A",
        align: "left",
        is_item_column: def.is_item_column,
      },
    ]);
    setSelectedFieldIdx(draftMappings.length);
  };

  const updateField = (idx: number, patch: Partial<TemplateFieldMapping>) => {
    setDraftMappings((prev) => prev.map((m, i) => (i === idx ? { ...m, ...patch } : m)));
  };

  const removeField = (idx: number) => {
    setDraftMappings((prev) => prev.filter((_, i) => i !== idx));
    setSelectedFieldIdx(null);
  };

  const onFieldPointerDown = (e: React.PointerEvent, idx: number) => {
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    setSelectedFieldIdx(idx);
    const f = draftMappings[idx];
    dragRef.current = {
      idx,
      startClientX: e.clientX,
      startClientY: e.clientY,
      origX: f.x,
      origY: f.y,
    };
  };

  const onFieldPointerMove = (e: React.PointerEvent) => {
    const drag = dragRef.current;
    const canvasEl = canvasRef.current;
    if (!drag || !canvasEl || !currentVersion) return;

    const rect = canvasEl.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    const scaleX = currentVersion.page_width / rect.width;
    const scaleY = currentVersion.page_height / rect.height;

    const nextX = Math.max(
      0,
      Math.min(
        currentVersion.page_width - 20,
        Math.round(drag.origX + (e.clientX - drag.startClientX) * scaleX)
      )
    );
    const nextY = Math.max(
      0,
      Math.min(
        currentVersion.page_height - 12,
        Math.round(drag.origY + (e.clientY - drag.startClientY) * scaleY)
      )
    );
    updateField(drag.idx, { x: nextX, y: nextY });
  };

  const onFieldPointerUp = () => {
    dragRef.current = null;
  };

  const selectedField =
    selectedFieldIdx !== null && draftMappings[selectedFieldIdx]
      ? draftMappings[selectedFieldIdx]
      : null;

  const isHtmlTemplate = currentVersion?.template_format === "html";
  const isPdfBg = Boolean(
    currentVersion &&
      !isHtmlTemplate &&
      (currentVersion.background_mime.toLowerCase().includes("pdf") ||
        currentVersion.background_filename.toLowerCase().endsWith(".pdf"))
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-[var(--text-primary)]">
            Invoice Template Editor
          </h1>
          <p className="mt-1 text-sm text-[var(--text-secondary)]">
            Upload your own HTML (inline CSS), PDF, PNG, or JPG invoice design, choose text or image-based PDF output, and customize email bodies.
          </p>
        </div>

        <button
          type="button"
          disabled={activating}
          onClick={handleUseBuiltInDefault}
          className="min-h-[44px] self-start rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] sm:self-auto"
        >
          Use Default (Blank Details Canvas)
        </button>
      </div>

      <AutomationSubnav />

      {/* Active Mode Banner */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] px-4 py-3 text-sm">
        <div>
          <span className="font-semibold text-[var(--text-primary)]">Active invoice template: </span>
          <span className="text-[var(--text-secondary)]">
            {anyCustomActive
              ? (() => {
                  const act = templates.find((t) => t.is_active);
                  const ver = act?.versions.find((v) => v.id === act.active_version_id) || act?.versions[0];
                  return act ? `${act.name} v${ver?.version_number ?? 1} (${ver?.template_format ?? "overlay"})` : "Custom";
                })()
              : "Default (Blank Details Canvas) — generated purely from order data"}
          </span>
        </div>
        <span className="text-xs font-medium text-[var(--text-secondary)]">
          Global default INVOICE_OUTPUT: <strong>{defaultOutput}</strong>
        </span>
      </div>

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

      {/* Upload Template & Custom Font */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
          <h2 className="text-base font-semibold text-[var(--text-primary)]">
            Upload invoice template (HTML, PDF, PNG, JPG)
          </h2>
          <p className="mt-1 text-xs text-[var(--text-secondary)]">
            HTML templates preserve your design/CSS/logos verbatim. Missing tokens or{" "}
            <code>{"<tr data-mailnexa-row>"}</code> show non-blocking warnings unless strict mode is
            enabled, unused <code>{"{{...}}"}</code> tags are stripped at render time, and elements
            with <code>data-mailnexa-optional</code> auto-hide when all tokens inside are empty.
          </p>
          {uploadWarnings.length > 0 && (
            <div
              role="status"
              className="mt-3 rounded-lg border border-[var(--warning)] bg-[var(--warning-bg)] p-3 text-xs text-[var(--warning)]"
            >
              <p className="font-semibold">Template warnings (non-blocking — template can still be saved):</p>
              <ul className="mt-1 list-disc pl-4">
                {uploadWarnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}
          <form onSubmit={handleUploadTemplate} className="mt-3 space-y-3 text-sm">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="tpl-name" className="mb-1 block text-xs font-medium">
                  Template name *
                </label>
                <input
                  id="tpl-name"
                  type="text"
                  required
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  className="mn-input text-sm"
                />
              </div>
              <div>
                <label htmlFor="tpl-outfmt" className="mb-1 block text-xs font-medium">
                  Output format (INVOICE_OUTPUT)
                </label>
                <select
                  id="tpl-outfmt"
                  value={newOutputFormat}
                  onChange={(e) => setNewOutputFormat(e.target.value as "" | InvoiceOutputFormat)}
                  className="mn-select text-sm"
                >
                  <option value="">Inherit global default ({defaultOutput})</option>
                  <option value="pdf_text">pdf_text — Selectable text PDF</option>
                  <option value="pdf_image">pdf_image — 200 DPI image-only PDF</option>
                </select>
              </div>
            </div>
            <div>
              <label htmlFor="tpl-desc" className="mb-1 block text-xs font-medium">
                Description (optional)
              </label>
              <input
                id="tpl-desc"
                type="text"
                value={newDesc}
                onChange={(e) => setNewDesc(e.target.value)}
                className="mn-input text-sm"
              />
            </div>
            <div>
              <label htmlFor="tpl-file" className="mb-1 block text-xs font-medium">
                Template file (.html, .pdf, .png, .jpg) *
              </label>
              <input
                id="tpl-file"
                type="file"
                required
                accept=".html,.htm,.pdf,.png,.jpg,.jpeg,text/html,application/pdf,image/png,image/jpeg"
                onChange={(e) => void handleSelectTemplateFile(e.target.files?.[0] || null)}
                className="block w-full rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-2 text-sm"
              />
            </div>
            <button
              type="submit"
              disabled={uploading}
              className="min-h-[44px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] disabled:opacity-50"
            >
              {uploading ? "Uploading…" : "Create template (v1)"}
            </button>
          </form>
        </section>

        <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
          <h2 className="text-base font-semibold text-[var(--text-primary)]">
            Custom TTF fonts (for PDF/PNG/JPG overlay)
          </h2>
          <form onSubmit={handleUploadFont} className="mt-3 space-y-3 text-sm">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="font-name" className="mb-1 block text-xs font-medium">
                  Font name *
                </label>
                <input
                  id="font-name"
                  type="text"
                  required
                  placeholder="e.g. InterRegular"
                  value={fontName}
                  onChange={(e) => setFontName(e.target.value)}
                  className="mn-input text-sm"
                />
              </div>
              <div>
                <label htmlFor="font-file" className="mb-1 block text-xs font-medium">
                  TrueType font (.ttf) *
                </label>
                <input
                  id="font-file"
                  type="file"
                  required
                  accept=".ttf"
                  onChange={(e) => setFontFile(e.target.files?.[0] || null)}
                  className="block w-full rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-2 text-sm"
                />
              </div>
            </div>
            <button
              type="submit"
              disabled={uploadingFont}
              className="min-h-[44px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] disabled:opacity-50"
            >
              {uploadingFont ? "Uploading font…" : "Upload TTF font"}
            </button>
          </form>
        </section>
      </div>

      {/* Template Picker & Version Controls */}
      {!loading && templates.length === 0 ? (
        <div className="rounded-xl border border-dashed border-[var(--border-color)] bg-[var(--bg-surface)] p-8 text-center">
          <p className="text-sm text-[var(--text-secondary)]">
            No custom templates uploaded yet. Using the <strong>Default (Blank Details Canvas)</strong> template.
          </p>
        </div>
      ) : currentTemplate && currentVersion ? (
        <section className="space-y-5 rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
          <div className="flex flex-col gap-3 border-b border-[var(--border-color)] pb-4 lg:flex-row lg:items-end lg:justify-between">
            <div className="flex flex-wrap items-end gap-3">
              <div>
                <label htmlFor="sel-tpl" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                  Template
                </label>
                <select
                  id="sel-tpl"
                  value={currentTemplate.id}
                  onChange={(e) => {
                    const found = templates.find((t) => t.id === e.target.value);
                    if (found) selectTemplate(found);
                  }}
                  className="mn-select text-sm"
                >
                  {templates.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name} {t.is_active ? "(Active)" : ""}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label htmlFor="sel-ver" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                  Version ({currentVersion.template_format})
                </label>
                <select
                  id="sel-ver"
                  value={currentVersion.id}
                  onChange={(e) => {
                    const v = currentTemplate.versions.find((ver) => ver.id === e.target.value);
                    if (v) void loadVersionEditorState(v);
                  }}
                  className="mn-select text-sm"
                >
                  {currentTemplate.versions.map((v) => (
                    <option key={v.id} value={v.id}>
                      v{v.version_number} ({formatDateTime(v.created_at)})
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label htmlFor="ver-outfmt" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                  Version INVOICE_OUTPUT
                </label>
                <select
                  id="ver-outfmt"
                  value={draftOutputFormat}
                  onChange={(e) => setDraftOutputFormat(e.target.value as "" | InvoiceOutputFormat)}
                  className="mn-select text-sm"
                >
                  <option value="">Inherit global ({defaultOutput})</option>
                  <option value="pdf_text">pdf_text (Selectable text)</option>
                  <option value="pdf_image">pdf_image (200 DPI image)</option>
                </select>
              </div>

              <div className="pb-2">
                <StatusBadge status={currentTemplate.is_active ? "ACCEPTED" : "PENDING"} />
              </div>
            </div>

            <div className="flex flex-wrap gap-2">
              <a
                href={`/api/templates/versions/${currentVersion.id}/preview.pdf?items_count=12${
                  draftOutputFormat ? `&output_format=${draftOutputFormat}` : ""
                }`}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex min-h-[44px] items-center rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3.5 py-2 text-sm font-medium text-[var(--text-primary)] no-underline hover:bg-[var(--bg-subtle)]"
              >
                Preview PDF ({draftOutputFormat || defaultOutput})
              </a>
              <button
                type="button"
                disabled={savingVersion}
                onClick={handleSaveNewVersion}
                className="min-h-[44px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3.5 py-2 text-sm font-semibold text-[var(--text-primary)] disabled:opacity-50"
              >
                {savingVersion ? "Saving…" : `Save as v${currentTemplate.versions[0].version_number + 1}`}
              </button>
              <button
                type="button"
                disabled={activating}
                onClick={handleActivate}
                className="min-h-[44px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
              >
                {activating ? "Activating…" : "Set as active template"}
              </button>
            </div>
          </div>

          {currentVersion.validation_warnings && currentVersion.validation_warnings.length > 0 && (
            <div className="rounded-lg border border-[var(--warning)] bg-[var(--warning-bg)] p-3 text-xs text-[var(--warning)]">
              <p className="font-semibold">Template warnings (non-blocking):</p>
              <ul className="mt-1 list-disc pl-4">
                {currentVersion.validation_warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}

          {isHtmlTemplate ? (
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
              <div className="space-y-2">
                <label htmlFor="html-tpl-editor" className="block text-sm font-semibold text-[var(--text-primary)]">
                  HTML Template Source (filled unchanged except tokens)
                </label>
                <p className="text-xs text-[var(--text-secondary)]">{HTML_TOKEN_HINT}</p>
                <textarea
                  id="html-tpl-editor"
                  rows={18}
                  value={draftHtmlContent}
                  onChange={(e) => setDraftHtmlContent(e.target.value)}
                  className="w-full rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 font-mono text-xs text-[var(--text-primary)]"
                />
              </div>
              <div className="space-y-2">
                <p className="text-sm font-semibold text-[var(--text-primary)]">Live HTML Preview</p>
                <p className="text-xs text-[var(--text-secondary)]">
                  Preview of your raw template design before token injection and Chromium PDF rendering.
                </p>
                <iframe
                  title="HTML template live preview"
                  sandbox=""
                  srcDoc={draftHtmlContent}
                  className="h-[420px] w-full rounded-lg border border-[var(--border-color)] bg-white"
                />
              </div>
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
              {/* Drag-and-drop Canvas */}
              <div className="lg:col-span-2">
                <p className="mb-2 text-xs text-[var(--text-secondary)]">
                  Drag any dynamic field box across the design ({currentVersion.page_width}×
                  {currentVersion.page_height} pt). The dashed blue band marks the repeatable product-row region.
                </p>

                <div
                  ref={canvasRef}
                  onPointerMove={onFieldPointerMove}
                  onPointerUp={onFieldPointerUp}
                  style={{
                    aspectRatio: `${currentVersion.page_width} / ${currentVersion.page_height}`,
                  }}
                  className="relative w-full overflow-hidden rounded-lg border border-[var(--border-color)] bg-white select-none touch-none"
                >
                  {isPdfBg ? (
                    <iframe
                      title="Template PDF background"
                      src={`/api/templates/versions/${currentVersion.id}/background#toolbar=0&navpanes=0&scrollbar=0`}
                      className="pointer-events-none absolute inset-0 h-full w-full border-0"
                    />
                  ) : (
                    <img
                      src={`/api/templates/versions/${currentVersion.id}/background`}
                      alt={currentVersion.background_filename}
                      draggable={false}
                      className="pointer-events-none absolute inset-0 h-full w-full object-fill"
                    />
                  )}

                  <div
                    aria-hidden="true"
                    style={{
                      top: `${(draftRegion.y_start / currentVersion.page_height) * 100}%`,
                      height: `${
                        ((draftRegion.row_height * draftRegion.max_rows) /
                          currentVersion.page_height) *
                        100
                      }%`,
                    }}
                    className="pointer-events-none absolute inset-x-4 border-2 border-dashed border-blue-500/70 bg-blue-500/5"
                  />

                  {draftMappings.map((m, idx) => {
                    const leftPct = (m.x / currentVersion.page_width) * 100;
                    const topPct = (m.y / currentVersion.page_height) * 100;
                    const widthPct = (m.width / currentVersion.page_width) * 100;
                    const isSel = selectedFieldIdx === idx;
                    return (
                      <button
                        key={`${m.field_key}-${idx}`}
                        type="button"
                        onPointerDown={(e) => onFieldPointerDown(e, idx)}
                        style={{
                          left: `${leftPct}%`,
                          top: `${topPct}%`,
                          width: `${widthPct}%`,
                          color: m.color_hex,
                          textAlign: m.align,
                        }}
                        className={`absolute cursor-move truncate rounded border px-1.5 py-0.5 text-[11px] font-medium shadow-sm ${
                          isSel
                            ? "border-blue-600 bg-blue-50/95 ring-2 ring-blue-500"
                            : "border-slate-400/80 bg-white/85 hover:border-blue-500"
                        }`}
                      >
                        {`{{${m.field_key}}}`}
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Right Inspector */}
              <div className="space-y-5">
                <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-4">
                  <h3 className="text-sm font-semibold text-[var(--text-primary)]">Add dynamic field</h3>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {availableFields.map((def) => (
                      <button
                        key={def.key}
                        type="button"
                        onClick={() => handleAddField(def)}
                        className="rounded border border-[var(--border-color)] bg-[var(--bg-surface)] px-2 py-1 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
                      >
                        + {def.label}
                      </button>
                    ))}
                  </div>
                </div>

                {selectedField && selectedFieldIdx !== null && (
                  <div className="space-y-3 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-4 text-sm">
                    <div className="flex items-center justify-between gap-2">
                      <h3 className="font-semibold text-[var(--text-primary)]">
                        Field: {selectedField.field_key}
                      </h3>
                      <button
                        type="button"
                        onClick={() => removeField(selectedFieldIdx)}
                        className="text-xs font-semibold text-[var(--danger)] underline"
                      >
                        Remove
                      </button>
                    </div>

                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label htmlFor="fld-font" className="mb-1 block text-xs font-medium">
                          Font
                        </label>
                        <select
                          id="fld-font"
                          value={selectedField.font_family}
                          onChange={(e) =>
                            updateField(selectedFieldIdx, { font_family: e.target.value })
                          }
                          className="mn-select text-xs"
                        >
                          {BUILTIN_FONTS.map((f) => (
                            <option key={f} value={f}>
                              {f}
                            </option>
                          ))}
                          {fonts.map((f) => (
                            <option key={f.id} value={f.family_key}>
                              {f.name} (Custom)
                            </option>
                          ))}
                        </select>
                      </div>
                      <div>
                        <label htmlFor="fld-size" className="mb-1 block text-xs font-medium">
                          Size (pt)
                        </label>
                        <input
                          id="fld-size"
                          type="number"
                          min={5}
                          max={72}
                          step={0.5}
                          value={selectedField.font_size}
                          onChange={(e) =>
                            updateField(selectedFieldIdx, {
                              font_size: Number(e.target.value) || 10,
                            })
                          }
                          className="mn-input text-xs"
                        />
                      </div>
                      <div>
                        <label htmlFor="fld-align" className="mb-1 block text-xs font-medium">
                          Alignment
                        </label>
                        <select
                          id="fld-align"
                          value={selectedField.align}
                          onChange={(e) =>
                            updateField(selectedFieldIdx, {
                              align: e.target.value as "left" | "center" | "right",
                            })
                          }
                          className="mn-select text-xs"
                        >
                          <option value="left">Left</option>
                          <option value="center">Center</option>
                          <option value="right">Right</option>
                        </select>
                      </div>
                      <div>
                        <label htmlFor="fld-color" className="mb-1 block text-xs font-medium">
                          Color
                        </label>
                        <input
                          id="fld-color"
                          type="color"
                          value={selectedField.color_hex}
                          onChange={(e) =>
                            updateField(selectedFieldIdx, { color_hex: e.target.value })
                          }
                          className="h-[48px] w-full rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] p-1"
                        />
                      </div>
                      <div>
                        <label htmlFor="fld-x" className="mb-1 block text-xs font-medium">
                          X (pt)
                        </label>
                        <input
                          id="fld-x"
                          type="number"
                          value={selectedField.x}
                          onChange={(e) =>
                            updateField(selectedFieldIdx, { x: Number(e.target.value) || 0 })
                          }
                          className="mn-input text-xs"
                        />
                      </div>
                      <div>
                        <label htmlFor="fld-y" className="mb-1 block text-xs font-medium">
                          Y (pt)
                        </label>
                        <input
                          id="fld-y"
                          type="number"
                          value={selectedField.y}
                          onChange={(e) =>
                            updateField(selectedFieldIdx, { y: Number(e.target.value) || 0 })
                          }
                          className="mn-input text-xs"
                        />
                      </div>
                    </div>
                  </div>
                )}

                <div className="space-y-3 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-4 text-sm">
                  <h3 className="font-semibold text-[var(--text-primary)]">
                    Repeatable product-row region
                  </h3>
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label htmlFor="reg-y" className="mb-1 block text-xs font-medium">
                        Start Y (pt)
                      </label>
                      <input
                        id="reg-y"
                        type="number"
                        value={draftRegion.y_start}
                        onChange={(e) =>
                          setDraftRegion((r) => ({ ...r, y_start: Number(e.target.value) || 0 }))
                        }
                        className="mn-input text-xs"
                      />
                    </div>
                    <div>
                      <label htmlFor="reg-rh" className="mb-1 block text-xs font-medium">
                        Row height (pt)
                      </label>
                      <input
                        id="reg-rh"
                        type="number"
                        min={10}
                        max={100}
                        value={draftRegion.row_height}
                        onChange={(e) =>
                          setDraftRegion((r) => ({
                            ...r,
                            row_height: Number(e.target.value) || 20,
                          }))
                        }
                        className="mn-input text-xs"
                      />
                    </div>
                    <div>
                      <label htmlFor="reg-max" className="mb-1 block text-xs font-medium">
                        Max rows / page
                      </label>
                      <input
                        id="reg-max"
                        type="number"
                        min={1}
                        max={100}
                        value={draftRegion.max_rows}
                        onChange={(e) =>
                          setDraftRegion((r) => ({ ...r, max_rows: Number(e.target.value) || 1 }))
                        }
                        className="mn-input text-xs"
                      />
                    </div>
                    <div className="flex items-center pt-5">
                      <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs font-medium">
                        <input
                          type="checkbox"
                          checked={draftRegion.overflow_to_continuation}
                          onChange={(e) =>
                            setDraftRegion((r) => ({
                              ...r,
                              overflow_to_continuation: e.target.checked,
                            }))
                          }
                        />
                        <span>Overflow pages</span>
                      </label>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          )}
        </section>
      ) : null}

      {/* Global Output Format & Custom Email Body Template */}
      <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
        <h2 className="text-base font-semibold text-[var(--text-primary)]">
          Output Format (INVOICE_OUTPUT) &amp; Custom Email Body
        </h2>
        <p className="mt-1 text-xs text-[var(--text-secondary)]">
          Choose the default PDF output mode and optionally supply your own HTML email body template. A plain-text fallback is always generated automatically.
        </p>

        {emailWarnings.length > 0 && (
          <div className="mt-3 rounded-lg border border-[var(--warning)] bg-[var(--warning-bg)] p-3 text-xs text-[var(--warning)]">
            <p className="font-semibold">Email body token warnings:</p>
            <ul className="mt-1 list-disc pl-4">
              {emailWarnings.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          </div>
        )}

        <form onSubmit={handleSaveEmailBodySettings} className="mt-4 space-y-4 text-sm">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div>
              <label htmlFor="default-invoice-output" className="mb-1 block text-xs font-medium">
                Default INVOICE_OUTPUT
              </label>
              <select
                id="default-invoice-output"
                value={defaultOutput}
                onChange={(e) => setDefaultOutput(e.target.value as InvoiceOutputFormat)}
                className="mn-select text-sm"
              >
                <option value="pdf_text">pdf_text — Selectable text PDF</option>
                <option value="pdf_image">pdf_image — 200 DPI image-only PDF (no text layer)</option>
              </select>
            </div>

            <div>
              <label htmlFor="custom-email-subject" className="mb-1 block text-xs font-medium">
                Custom email subject (optional, supports tokens)
              </label>
              <input
                id="custom-email-subject"
                type="text"
                placeholder="Invoice {{invoice_number}} for Order {{order_id}}"
                value={customSubject}
                onChange={(e) => setCustomSubject(e.target.value)}
                className="mn-input text-sm"
              />
            </div>
          </div>

          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <label className="inline-flex cursor-pointer items-center gap-2 text-sm font-medium text-[var(--text-primary)]">
              <input
                type="checkbox"
                checked={embedInvoiceImage}
                onChange={(e) => setEmbedInvoiceImage(e.target.checked)}
              />
              <span>Embed page 1 of the invoice as an inline image inside the email body</span>
            </label>

            <div>
              <label htmlFor="upload-email-html" className="sr-only">
                Upload HTML email body
              </label>
              <input
                id="upload-email-html"
                type="file"
                accept=".html,.htm,text/html"
                onChange={(e) => void handleUploadEmailHtmlFile(e.target.files?.[0] || null)}
                className="text-xs text-[var(--text-secondary)]"
              />
            </div>
          </div>

          <div>
            <label htmlFor="custom-email-html" className="mb-1 block text-xs font-medium">
              Custom HTML email body (leave blank to use default clean email body)
            </label>
            <textarea
              id="custom-email-html"
              rows={8}
              placeholder="<p>Hello {{customer_name}},</p><p>Invoice {{invoice_number}} for {{grand_total}} is attached.</p>"
              value={customEmailHtml}
              onChange={(e) => setCustomEmailHtml(e.target.value)}
              className="w-full rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 font-mono text-xs text-[var(--text-primary)]"
            />
          </div>

          <button
            type="submit"
            disabled={savingEmailSettings}
            className="min-h-[44px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
          >
            {savingEmailSettings ? "Saving…" : "Save output & email body settings"}
          </button>
        </form>
      </section>
    </div>
  );
}
