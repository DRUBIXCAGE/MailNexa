"use client";

import { useCallback, useEffect, useState } from "react";
import { AutomationSubnav } from "@/components/AutomationSubnav";
import { StatusBadge } from "@/components/StatusBadge";
import { ThemeToggle } from "@/components/ThemeToggle";
import { notifyToast } from "@/components/ToastViewport";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type {
  AccountAuditLog,
  BillingProfile,
  BillingProfilePayload,
  ProviderPreset,
  SecurityMode,
  SmtpAccount,
  SmtpAccountCsvImportResult,
} from "@/lib/types";

export default function SettingsPage() {
  const [providers, setProviders] = useState<ProviderPreset[]>([]);
  const [accounts, setAccounts] = useState<SmtpAccount[]>([]);
  const [auditLogs, setAuditLogs] = useState<AccountAuditLog[]>([]);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [accountName, setAccountName] = useState("");
  const [clientKey, setClientKey] = useState("");
  const [provider, setProvider] = useState("custom_smtp");
  const [awsRegion, setAwsRegion] = useState("us-east-1");
  const [smtpHost, setSmtpHost] = useState("");
  const [smtpPort, setSmtpPort] = useState("587");
  const [securityMode, setSecurityMode] = useState<SecurityMode>("STARTTLS");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [hasSavedPassword, setHasSavedPassword] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [senderName, setSenderName] = useState("");
  const [senderEmail, setSenderEmail] = useState("");
  const [perMinuteLimit, setPerMinuteLimit] = useState("20");
  const [dailyLimit, setDailyLimit] = useState("500");
  const [isDefault, setIsDefault] = useState(true);
  const [smtpBillingProfileId, setSmtpBillingProfileId] = useState<string>("");

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [sendingTestId, setSendingTestId] = useState<string | null>(null);
  const [resumingId, setResumingId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [importingCsv, setImportingCsv] = useState(false);
  const [csvResult, setCsvResult] = useState<SmtpAccountCsvImportResult | null>(null);

  const [banner, setBanner] = useState<{ ok: boolean; text: string } | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  const [billingProfiles, setBillingProfiles] = useState<BillingProfile[]>([]);
  const [editingBillingId, setEditingBillingId] = useState<string | null>(null);
  const [billingForm, setBillingForm] = useState<BillingProfilePayload>({
    profile_name: "",
    business_name: "",
    business_email: "",
    business_phone: "",
    business_address: "",
    tax_id: "",
    payment_method: "",
    bank_name: "",
    bank_account_number: "",
    routing_number: "",
    swift_code: "",
    payment_link: "",
    payment_instructions: "",
    default_tax_label: "",
    is_default: false,
    smtp_account_ids: [],
  });
  const [savingBilling, setSavingBilling] = useState(false);
  const [deletingBillingId, setDeletingBillingId] = useState<string | null>(null);

  const resetBillingForm = useCallback((existingCount: number) => {
    setEditingBillingId(null);
    setBillingForm({
      profile_name: "",
      business_name: "",
      business_email: "",
      business_phone: "",
      business_address: "",
      tax_id: "",
      payment_method: "",
      bank_name: "",
      bank_account_number: "",
      routing_number: "",
      swift_code: "",
      payment_link: "",
      payment_instructions: "",
      default_tax_label: "",
      is_default: existingCount === 0,
      smtp_account_ids: [],
    });
  }, []);

  const resetForm = useCallback((existingCount: number) => {
    setEditingId(null);
    setAccountName("");
    setClientKey("");
    setProvider("custom_smtp");
    setAwsRegion("us-east-1");
    setSmtpHost("");
    setSmtpPort("587");
    setSecurityMode("STARTTLS");
    setUsername("");
    setPassword("");
    setHasSavedPassword(false);
    setShowPassword(false);
    setSenderName("");
    setSenderEmail("");
    setPerMinuteLimit("20");
    setDailyLimit("500");
    setIsDefault(existingCount === 0);
    setSmtpBillingProfileId("");
    setFieldErrors({});
  }, []);

  const loadAll = useCallback(async () => {
    try {
      const [prov, accts, logs, bps] = await Promise.all([
        api.listSmtpProviders(),
        api.listSmtpAccounts(),
        api.listSmtpAccountAuditLogs(),
        api.listBillingProfiles(),
      ]);
      setProviders(prov);
      setAccounts(accts);
      setAuditLogs(logs);
      setBillingProfiles(bps);
      return accts;
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to load SMTP accounts.";
      setBanner({ ok: false, text: msg });
      notifyToast("error", msg);
      return [];
    } finally {
      setLoading(false);
    }
  }, []);

  const handleStartEditBilling = (bp: BillingProfile) => {
    setEditingBillingId(bp.id);
    setBillingForm({
      profile_name: bp.profile_name,
      business_name: bp.business_name,
      business_email: bp.business_email,
      business_phone: bp.business_phone,
      business_address: bp.business_address,
      tax_id: bp.tax_id,
      payment_method: bp.payment_method,
      bank_name: bp.bank_name,
      bank_account_number: bp.bank_account_number,
      routing_number: bp.routing_number,
      swift_code: bp.swift_code,
      payment_link: bp.payment_link,
      payment_instructions: bp.payment_instructions,
      default_tax_label: bp.default_tax_label || "",
      is_default: bp.is_default,
      smtp_account_ids: bp.smtp_account_ids || [],
    });
    setBanner(null);
  };

  const handleToggleBillingSmtp = (smtpId: string) => {
    setBillingForm((prev) => {
      const exists = prev.smtp_account_ids.includes(smtpId);
      return {
        ...prev,
        smtp_account_ids: exists
          ? prev.smtp_account_ids.filter((id) => id !== smtpId)
          : [...prev.smtp_account_ids, smtpId],
      };
    });
  };

  const handleSaveBillingProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (savingBilling) return;
    setSavingBilling(true);
    try {
      const saved = editingBillingId
        ? await api.updateBillingProfile(editingBillingId, billingForm)
        : await api.createBillingProfile(billingForm);
      const okMsg = `${editingBillingId ? "Updated" : "Created"} US billing profile "${saved.profile_name}"${
        saved.connected_smtp_names.length > 0
          ? ` connected to ${saved.connected_smtp_names.length} SMTP account(s)`
          : ""
      }.`;
      setBanner({ ok: true, text: okMsg });
      notifyToast("success", okMsg);
      await loadAll();
      resetBillingForm(billingProfiles.length + (editingBillingId ? 0 : 1));
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Could not save billing profile.";
      setBanner({ ok: false, text: errMsg });
      notifyToast("error", errMsg);
    } finally {
      setSavingBilling(false);
    }
  };

  const handleDeleteBillingProfile = async (bp: BillingProfile) => {
    if (deletingBillingId) return;
    setDeletingBillingId(bp.id);
    try {
      await api.deleteBillingProfile(bp.id);
      const okMsg = `Deleted billing profile "${bp.profile_name}".`;
      setBanner({ ok: true, text: okMsg });
      notifyToast("success", okMsg);
      if (editingBillingId === bp.id) {
        resetBillingForm(Math.max(0, billingProfiles.length - 1));
      }
      await loadAll();
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Could not delete billing profile.";
      setBanner({ ok: false, text: errMsg });
      notifyToast("error", errMsg);
    } finally {
      setDeletingBillingId(null);
    }
  };

  useEffect(() => {
    loadAll().then((accts) => {
      if (accts.length > 0 && !editingId) {
        setIsDefault(false);
      }
    });
  }, [loadAll, editingId]);

  const currentPreset = providers.find((p) => p.key === provider);

  const handleProviderChange = (nextKey: string) => {
    setProvider(nextKey);
    const preset = providers.find((p) => p.key === nextKey);
    if (!preset) return;
    if (nextKey === "amazon_ses") {
      const reg = awsRegion.trim() || "us-east-1";
      setSmtpHost(`email-smtp.${reg}.amazonaws.com`);
    } else if (preset.default_host) {
      setSmtpHost(preset.default_host);
    }
    setSmtpPort(String(preset.default_port));
    setSecurityMode(preset.default_security_mode);
    if (preset.default_username) {
      setUsername(preset.default_username);
    }
    setFieldErrors({});
  };

  const handleAwsRegionChange = (nextRegion: string) => {
    setAwsRegion(nextRegion);
    if (provider === "amazon_ses" && nextRegion.trim()) {
      setSmtpHost(`email-smtp.${nextRegion.trim().toLowerCase()}.amazonaws.com`);
    }
  };

  const handleStartEdit = (acct: SmtpAccount) => {
    setEditingId(acct.id);
    setAccountName(acct.name);
    setClientKey(acct.client_key || "");
    setProvider(acct.provider);
    setAwsRegion(acct.aws_region || "us-east-1");
    setSmtpHost(acct.smtp_host);
    setSmtpPort(String(acct.smtp_port));
    setSecurityMode(acct.security_mode);
    setUsername(acct.username);
    setPassword("");
    setHasSavedPassword(acct.has_password);
    setSenderName(acct.sender_name);
    setSenderEmail(acct.sender_email);
    setPerMinuteLimit(String(acct.per_minute_limit));
    setDailyLimit(String(acct.daily_limit));
    setIsDefault(acct.is_default);
    setSmtpBillingProfileId(acct.billing_profile_id || "");
    setFieldErrors({});
    setBanner(null);
  };

  const validateField = (name: string, value: string): string => {
    if (name === "account_name" && !value.trim()) {
      return "Enter a display name for this SMTP account (e.g. Store US - SES).";
    }
    if (name === "smtp_host" && !value.trim()) {
      return "Enter your SMTP server hostname (for example, smtp.gmail.com).";
    }
    if (name === "smtp_port") {
      const n = Number(value);
      if (!Number.isInteger(n) || n < 1 || n > 65535) {
        return "Port must be a whole number between 1 and 65535.";
      }
    }
    if (name === "sender_email") {
      if (!value.trim()) return "Sender email is required.";
      if (!value.includes("@")) return "Email is missing the @ sign.";
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim())) {
        return "Enter an email address in the format billing@yourdomain.com.";
      }
    }
    if (name === "per_minute_limit" || name === "daily_limit") {
      const n = Number(value);
      if (!Number.isInteger(n) || n < 1) {
        return "Limit must be a whole number of at least 1.";
      }
    }
    return "";
  };

  const validateAll = (): boolean => {
    const nextErrors: Record<string, string> = {};
    const checks: [string, string][] = [
      ["account_name", accountName],
      ["smtp_host", smtpHost],
      ["smtp_port", smtpPort],
      ["sender_email", senderEmail],
      ["per_minute_limit", perMinuteLimit],
      ["daily_limit", dailyLimit],
    ];
    for (const [k, v] of checks) {
      const err = validateField(k, v);
      if (err) nextErrors[k] = err;
    }
    setFieldErrors(nextErrors);
    return Object.keys(nextErrors).length === 0;
  };

  const handleSaveAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!validateAll() || saving) return;
    setSaving(true);
    setBanner(null);
    try {
      const payload = {
        name: accountName.trim(),
        client_key: clientKey.trim() || null,
        provider,
        aws_region: provider === "amazon_ses" ? awsRegion.trim() : null,
        smtp_host: smtpHost.trim(),
        smtp_port: Number(smtpPort),
        security_mode: securityMode,
        username: username.trim(),
        password: password || undefined,
        sender_name: senderName.trim() || accountName.trim(),
        sender_email: senderEmail.trim(),
        per_minute_limit: Number(perMinuteLimit),
        daily_limit: Number(dailyLimit),
        is_default: isDefault,
        billing_profile_id: smtpBillingProfileId || null,
      };
      const saved = editingId
        ? await api.updateSmtpAccount(editingId, payload)
        : await api.createSmtpAccount(payload);
      const okMsg = `${editingId ? "Updated" : "Saved"} SMTP account "${saved.name}" (${saved.sender_domain}). Passwords are stored encrypted and never returned.`;
      setBanner({ ok: true, text: okMsg });
      notifyToast("success", okMsg);
      const latest = await loadAll();
      resetForm(latest.length);
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "Could not save SMTP account.";
      setBanner({ ok: false, text: errMsg });
      notifyToast("error", errMsg);
    } finally {
      setSaving(false);
    }
  };

  const handleTestAccount = async (acct: SmtpAccount) => {
    if (testingId) return;
    setTestingId(acct.id);
    setBanner(null);
    try {
      const res = await api.testSmtpAccount(acct.id);
      setBanner({
        ok: res.success,
        text: `[${acct.name}] ${res.message}`,
      });
      await loadAll();
    } catch (err) {
      setBanner({
        ok: false,
        text: err instanceof Error ? err.message : "Connection test failed.",
      });
    } finally {
      setTestingId(null);
    }
  };

  const handleSendTestEmail = async (acct: SmtpAccount) => {
    if (sendingTestId) return;
    setSendingTestId(acct.id);
    setBanner(null);
    try {
      const job = await api.sendTestEmail(undefined, acct.id);
      setBanner({
        ok: job.state === "ACCEPTED",
        text:
          job.state === "ACCEPTED"
            ? `[${acct.name}] Test email accepted for ${job.recipient} (${job.smtp_response || "250 OK"}).`
            : `[${acct.name}] Test email ${job.state}: ${job.error_detail || job.smtp_response || "Unknown error"}`,
      });
    } catch (err) {
      setBanner({
        ok: false,
        text: err instanceof Error ? err.message : "Failed to send test email.",
      });
    } finally {
      setSendingTestId(null);
    }
  };

  const handleResumeAccount = async (acct: SmtpAccount) => {
    if (resumingId) return;
    setResumingId(acct.id);
    setBanner(null);
    try {
      await api.resumeSmtpAccount(acct.id);
      setBanner({ ok: true, text: `Resumed SMTP account "${acct.name}" to ACTIVE.` });
      await loadAll();
    } catch (err) {
      setBanner({
        ok: false,
        text: err instanceof Error ? err.message : "Could not resume account.",
      });
    } finally {
      setResumingId(null);
    }
  };

  const handleDeleteAccount = async (acct: SmtpAccount) => {
    if (deletingId) return;
    setDeletingId(acct.id);
    setBanner(null);
    try {
      await api.deleteSmtpAccount(acct.id);
      if (editingId === acct.id) resetForm(accounts.length - 1);
      setBanner({ ok: true, text: `Deleted SMTP account "${acct.name}".` });
      await loadAll();
    } catch (err) {
      setBanner({
        ok: false,
        text: err instanceof Error ? err.message : "Could not delete account.",
      });
    } finally {
      setDeletingId(null);
    }
  };

  const handleImportCsv = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!csvFile || importingCsv) {
      setBanner({ ok: false, text: "Choose a CSV file of SMTP accounts before uploading." });
      return;
    }
    setImportingCsv(true);
    setBanner(null);
    try {
      const res = await api.uploadSmtpAccountsCsv(csvFile);
      setCsvResult(res);
      setBanner({
        ok: res.rejected_count === 0,
        text: `Imported ${res.imported_count} SMTP account(s); rejected ${res.rejected_count} row(s).`,
      });
      await loadAll();
    } catch (err) {
      setBanner({
        ok: false,
        text: err instanceof Error ? err.message : "CSV account import failed.",
      });
    } finally {
      setImportingCsv(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-[var(--text-primary)]">
          SMTP Settings &amp; Accounts
        </h1>
        <p className="mt-1 text-sm text-[var(--text-secondary)]">
          Configure one or more SMTP accounts by provider, set per-minute/daily hard limits, import
          accounts via CSV, and test connections. Credentials stay encrypted and masked.
        </p>
      </div>

      <AutomationSubnav />

      {banner && (
        <div
          role={banner.ok ? "status" : "alert"}
          className={`rounded-xl border p-4 text-sm ${
            banner.ok
              ? "border-[var(--success)] bg-[var(--success-bg)] text-[var(--success)]"
              : "border-[var(--danger)] bg-[var(--danger-bg)] text-[var(--danger)]"
          }`}
        >
          {banner.text}
        </div>
      )}

      {/* Saved SMTP accounts */}
      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-[var(--text-primary)]">
            Saved SMTP accounts ({accounts.length})
          </h2>
          {editingId && (
            <button
              type="button"
              onClick={() => resetForm(accounts.length)}
              className="min-h-[36px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
            >
              + Add new account instead
            </button>
          )}
        </div>

        {loading ? (
          <p className="text-sm text-[var(--text-secondary)]">Loading SMTP accounts…</p>
        ) : accounts.length === 0 ? (
          <div className="rounded-xl border border-dashed border-[var(--border-color)] bg-[var(--bg-surface)] p-6 text-center text-sm text-[var(--text-secondary)]">
            No SMTP accounts configured yet. Add your first sender below or import a CSV of accounts.
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {accounts.map((acct) => (
              <article
                key={acct.id}
                className="flex flex-col justify-between gap-4 rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-4"
              >
                <div className="space-y-2">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <h3 className="truncate text-base font-semibold text-[var(--text-primary)]">
                        {acct.name}
                        {acct.is_default ? (
                          <span className="ml-2 rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--accent)]">
                            Default
                          </span>
                        ) : null}
                      </h3>
                      <p className="truncate text-xs text-[var(--text-secondary)]">
                        {acct.provider_label} · Domain: <strong>{acct.sender_domain}</strong>
                        {acct.client_key ? ` · Pool: ${acct.client_key}` : ""}
                      </p>
                    </div>
                    <StatusBadge status={acct.status} />
                  </div>

                  {acct.paused_reason && acct.status !== "ACTIVE" && (
                    <p className="rounded-md border border-[var(--warning)] bg-[var(--warning-bg)] p-2 text-xs text-[var(--warning)]">
                      {acct.paused_reason}
                    </p>
                  )}

                  <dl className="grid grid-cols-1 gap-x-4 gap-y-1.5 text-xs sm:grid-cols-2">
                    <div className="min-w-0">
                      <dt className="text-[var(--text-secondary)]">Host &amp; Port</dt>
                      <dd className="truncate font-medium text-[var(--text-primary)]">
                        {acct.smtp_host}:{acct.smtp_port} ({acct.security_mode})
                      </dd>
                    </div>
                    <div className="min-w-0">
                      <dt className="text-[var(--text-secondary)]">Sender</dt>
                      <dd className="truncate font-medium text-[var(--text-primary)]">
                        {acct.sender_name ? `${acct.sender_name} <${acct.sender_email}>` : acct.sender_email}
                      </dd>
                    </div>
                    <div className="min-w-0">
                      <dt className="text-[var(--text-secondary)]">Username &amp; Password</dt>
                      <dd className="truncate text-[var(--text-primary)]">
                        {acct.username || "(none)"} ·{" "}
                        <span className="font-mono">{acct.masked_password || "(none)"}</span>
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[var(--text-secondary)]">Usage vs Limits</dt>
                      <dd className="font-medium text-[var(--text-primary)]">
                        {acct.sent_last_minute}/{acct.per_minute_limit} per min · {acct.sent_today}/
                        {acct.daily_limit} today
                      </dd>
                    </div>
                    <div className="sm:col-span-2">
                      <dt className="text-[var(--text-secondary)]">Connected US Billing Profile</dt>
                      <dd className="truncate font-medium text-[var(--text-primary)]">
                        {acct.billing_profile_name || "Uses default billing profile"}
                      </dd>
                    </div>
                    <div className="sm:col-span-2">
                      <dt className="text-[var(--text-secondary)]">Total Sendouts</dt>
                      <dd className="font-medium text-[var(--text-primary)]">
                        <span className="font-semibold">{acct.sent_total}</span> sent total (
                        <span className="text-[var(--success)]">{acct.accepted_total} accepted</span> ·{" "}
                        <span className="text-[var(--danger)]">{acct.failed_total} failed/rejected</span>)
                      </dd>
                    </div>
                  </dl>

                  {acct.last_test_status && (
                    <p className="text-xs text-[var(--text-secondary)]">
                      Last connection test: <strong>{acct.last_test_status}</strong>
                      {acct.last_tested_at ? ` (${formatDateTime(acct.last_tested_at)})` : ""}
                    </p>
                  )}
                </div>

                <div className="flex flex-wrap gap-2 border-t border-[var(--border-color)] pt-3">
                  <button
                    type="button"
                    onClick={() => handleStartEdit(acct)}
                    className="min-h-[36px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    disabled={testingId === acct.id}
                    onClick={() => handleTestAccount(acct)}
                    className="min-h-[36px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] disabled:opacity-50"
                  >
                    {testingId === acct.id ? "Testing…" : "Test connection"}
                  </button>
                  <button
                    type="button"
                    disabled={sendingTestId === acct.id}
                    onClick={() => handleSendTestEmail(acct)}
                    className="min-h-[36px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3 py-1 text-xs font-medium text-[var(--text-primary)] hover:opacity-90 disabled:opacity-50"
                  >
                    {sendingTestId === acct.id ? "Sending…" : "Send test"}
                  </button>
                  {acct.status !== "ACTIVE" && (
                    <button
                      type="button"
                      disabled={resumingId === acct.id}
                      onClick={() => handleResumeAccount(acct)}
                      className="min-h-[36px] rounded-lg bg-[var(--accent)] px-3 py-1 text-xs font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
                    >
                      {resumingId === acct.id ? "Resuming…" : "Resume"}
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={deletingId === acct.id}
                    onClick={() => handleDeleteAccount(acct)}
                    className="min-h-[36px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1 text-xs font-medium text-[var(--danger)] hover:bg-[var(--danger-bg)] disabled:opacity-50"
                  >
                    Delete
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      {/* Add / Edit SMTP account form */}
      <form
        onSubmit={handleSaveAccount}
        noValidate
        className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5 sm:p-6"
      >
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-[var(--text-primary)]">
            {editingId ? "Edit SMTP account" : "Add SMTP account"}
          </h2>
          {editingId && (
            <button
              type="button"
              onClick={() => resetForm(accounts.length)}
              className="text-xs font-medium text-[var(--accent)] underline"
            >
              Cancel editing
            </button>
          )}
        </div>

        <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
          <div>
            <label htmlFor="account-name" className="mb-1.5 block text-sm font-medium text-[var(--text-primary)]">
              Account / Store label *
            </label>
            <input
              id="account-name"
              type="text"
              value={accountName}
              onChange={(e) => setAccountName(e.target.value)}
              placeholder="Store Alpha — SES"
              className={`mn-input ${fieldErrors.account_name ? "user-invalid-fallback" : ""}`}
            />
            {fieldErrors.account_name && (
              <p className="mt-1 text-xs text-[var(--danger)]">{fieldErrors.account_name}</p>
            )}
          </div>

          <div>
            <label htmlFor="client-key" className="mb-1.5 block text-sm font-medium text-[var(--text-primary)]">
              Client / Pool Key (optional)
            </label>
            <input
              id="client-key"
              type="text"
              value={clientKey}
              onChange={(e) => setClientKey(e.target.value)}
              placeholder="store-alpha"
              className="mn-input"
            />
            <p className="mt-1 text-xs text-[var(--text-secondary)]">
              Groups multiple SMTP accounts on the same domain into one sending pool. Never crosses domains.
            </p>
          </div>

          <div>
            <label htmlFor="smtp-provider" className="mb-1.5 block text-sm font-medium text-[var(--text-primary)]">
              Provider
            </label>
            <select
              id="smtp-provider"
              value={provider}
              onChange={(e) => handleProviderChange(e.target.value)}
              className="mn-select"
            >
              {providers.map((p) => (
                <option key={p.key} value={p.key}>
                  {p.label}
                </option>
              ))}
            </select>
            {currentPreset && (
              <p className="mt-1 text-xs text-[var(--text-secondary)]">{currentPreset.hint}</p>
            )}
          </div>

          {provider === "amazon_ses" && (
            <div>
              <label htmlFor="aws-region" className="mb-1.5 block text-sm font-medium text-[var(--text-primary)]">
                AWS Region (for SES)
              </label>
              <input
                id="aws-region"
                type="text"
                value={awsRegion}
                onChange={(e) => handleAwsRegionChange(e.target.value)}
                placeholder="us-east-1"
                className="mn-input"
              />
              <p className="mt-1 text-xs text-[var(--text-secondary)]">
                Auto-fills email-smtp.&lt;region&gt;.amazonaws.com:587
              </p>
            </div>
          )}

          <div>
            <label htmlFor="smtp-host" className="mb-1.5 block text-sm font-medium text-[var(--text-primary)]">
              SMTP host *
            </label>
            <input
              id="smtp-host"
              type="text"
              value={smtpHost}
              onChange={(e) => setSmtpHost(e.target.value)}
              placeholder="smtp.example.com"
              className={`mn-input ${fieldErrors.smtp_host ? "user-invalid-fallback" : ""}`}
            />
            {fieldErrors.smtp_host && (
              <p className="mt-1 text-xs text-[var(--danger)]">{fieldErrors.smtp_host}</p>
            )}
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor="smtp-port" className="mb-1.5 block text-sm font-medium text-[var(--text-primary)]">
                Port *
              </label>
              <input
                id="smtp-port"
                type="number"
                value={smtpPort}
                onChange={(e) => setSmtpPort(e.target.value)}
                className="mn-input"
              />
              {fieldErrors.smtp_port && (
                <p className="mt-1 text-xs text-[var(--danger)]">{fieldErrors.smtp_port}</p>
              )}
            </div>
            <div>
              <label htmlFor="security-mode" className="mb-1.5 block text-sm font-medium text-[var(--text-primary)]">
                TLS / Encryption
              </label>
              <select
                id="security-mode"
                value={securityMode}
                onChange={(e) => setSecurityMode(e.target.value as SecurityMode)}
                className="mn-select"
              >
                <option value="STARTTLS">STARTTLS (Port 587)</option>
                <option value="SSL_TLS">SSL/TLS (Port 465)</option>
                <option value="NONE">None (Local relay only)</option>
              </select>
            </div>
          </div>

          <div>
            <label htmlFor="smtp-username" className="mb-1.5 block text-sm font-medium text-[var(--text-primary)]">
              Username
            </label>
            <input
              id="smtp-username"
              type="text"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder={currentPreset?.username_hint || ""}
              className="mn-input"
            />
          </div>

          <div>
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <label htmlFor="smtp-password" className="text-sm font-medium text-[var(--text-primary)]">
                Password / API key
              </label>
              <button
                type="button"
                onClick={() => setShowPassword((prev) => !prev)}
                className="text-xs font-medium text-[var(--accent)] underline"
              >
                {showPassword ? "Hide" : "Show"}
              </button>
            </div>
            <input
              id="smtp-password"
              type={showPassword ? "text" : "password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={hasSavedPassword ? "•••••• (leave blank to keep)" : ""}
              className="mn-input"
            />
            <p className="mt-1 text-xs text-[var(--text-secondary)]">
              {hasSavedPassword
                ? "Encrypted password saved on server. Leave blank to keep it."
                : "Encrypted with Fernet at rest; never returned to the browser."}
            </p>
          </div>

          <div>
            <label htmlFor="sender-name" className="mb-1.5 block text-sm font-medium text-[var(--text-primary)]">
              Sender name
            </label>
            <input
              id="sender-name"
              type="text"
              value={senderName}
              onChange={(e) => setSenderName(e.target.value)}
              placeholder="Acme Billing"
              className="mn-input"
            />
          </div>

          <div>
            <label htmlFor="sender-email" className="mb-1.5 block text-sm font-medium text-[var(--text-primary)]">
              Sender email *
            </label>
            <input
              id="sender-email"
              type="email"
              value={senderEmail}
              onChange={(e) => setSenderEmail(e.target.value)}
              placeholder="billing@yourdomain.com"
              className={`mn-input ${fieldErrors.sender_email ? "user-invalid-fallback" : ""}`}
            />
            {fieldErrors.sender_email && (
              <p className="mt-1 text-xs text-[var(--danger)]">{fieldErrors.sender_email}</p>
            )}
          </div>

          <div>
            <label htmlFor="per-min-limit" className="mb-1.5 block text-sm font-medium text-[var(--text-primary)]">
              Hard limit per minute *
            </label>
            <input
              id="per-min-limit"
              type="number"
              min={1}
              value={perMinuteLimit}
              onChange={(e) => setPerMinuteLimit(e.target.value)}
              className="mn-input"
            />
            {fieldErrors.per_minute_limit && (
              <p className="mt-1 text-xs text-[var(--danger)]">{fieldErrors.per_minute_limit}</p>
            )}
          </div>

          <div>
            <label htmlFor="daily-limit" className="mb-1.5 block text-sm font-medium text-[var(--text-primary)]">
              Hard daily limit *
            </label>
            <input
              id="daily-limit"
              type="number"
              min={1}
              value={dailyLimit}
              onChange={(e) => setDailyLimit(e.target.value)}
              className="mn-input"
            />
            {fieldErrors.daily_limit && (
              <p className="mt-1 text-xs text-[var(--danger)]">{fieldErrors.daily_limit}</p>
            )}
          </div>

          <div className="md:col-span-2">
            <label htmlFor="smtp-billing-profile" className="mb-1.5 block text-sm font-medium text-[var(--text-primary)]">
              Connected US Billing Profile
            </label>
            <select
              id="smtp-billing-profile"
              value={smtpBillingProfileId}
              onChange={(e) => setSmtpBillingProfileId(e.target.value)}
              className="mn-select"
            >
              <option value="">Use default US billing profile</option>
              {billingProfiles.map((bp) => (
                <option key={bp.id} value={bp.id}>
                  {bp.profile_name}
                  {bp.business_name ? ` — ${bp.business_name}` : ""}
                  {bp.is_default ? " (Default)" : ""}
                </option>
              ))}
            </select>
            <p className="mt-1 text-xs text-[var(--text-secondary)]">
              Invoices sent through this SMTP account use this US billing profile&apos;s company, EIN, ACH/wire bank, and payment link details.
            </p>
          </div>
        </div>

        <label className="mt-4 inline-flex cursor-pointer items-center gap-2 text-sm text-[var(--text-primary)]">
          <input
            type="checkbox"
            checked={isDefault}
            onChange={(e) => setIsDefault(e.target.checked)}
            className="h-4 w-4 accent-[var(--accent)]"
          />
          <span>Set as default SMTP account for single-store sends and test emails</span>
        </label>

        <div className="mt-5 flex flex-wrap gap-3 border-t border-[var(--border-color)] pt-4">
          <button
            type="submit"
            disabled={saving}
            className="min-h-[44px] rounded-lg bg-[var(--accent)] px-5 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
          >
            {saving ? "Saving…" : editingId ? "Save account changes" : "Add SMTP account"}
          </button>
        </div>
      </form>

      {/* US Billing Profiles (Create, Edit, Delete & Connect to SMTP) */}
      <section className="space-y-4 rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-[var(--text-primary)]">
              US Billing Profiles ({billingProfiles.length})
            </h2>
            <p className="mt-1 text-xs text-[var(--text-secondary)]">
              Create, edit, and connect USA company billing details (company, phone number, address,
              EIN, ACH/wire bank, or payment link) to one or more SMTP accounts.{" "}
              <strong>All fields are optional</strong> — empty fields are never added to invoices.
              Tokens: <code>{"{{business_name}}"}</code>, <code>{"{{business_phone}}"}</code>,{" "}
              <code>{"{{business_tax_id}}"}</code>, <code>{"{{bank_name}}"}</code>,{" "}
              <code>{"{{routing_number}}"}</code>, <code>{"{{bank_account_number}}"}</code>,{" "}
              <code>{"{{swift_code}}"}</code>, <code>{"{{payment_link}}"}</code>.
            </p>
          </div>
          {editingBillingId && (
            <button
              type="button"
              onClick={() => resetBillingForm(billingProfiles.length)}
              className="min-h-[36px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
            >
              + Create new billing profile
            </button>
          )}
        </div>

        {billingProfiles.length > 0 && (
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            {billingProfiles.map((bp) => (
              <article
                key={bp.id}
                className="flex flex-col justify-between gap-3 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-4 text-xs"
              >
                <div className="space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="font-semibold text-[var(--text-primary)]">
                      {bp.profile_name}
                      {bp.is_default ? (
                        <span className="ml-2 rounded bg-[var(--bg-surface)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--accent)]">
                          Default
                        </span>
                      ) : null}
                    </h3>
                    {bp.default_tax_label ? (
                      <span className="text-[11px] text-[var(--text-secondary)]">
                        Tax label: {bp.default_tax_label}
                      </span>
                    ) : null}
                  </div>
                  {(bp.business_name || bp.business_email || bp.business_phone || bp.tax_id) && (
                    <p className="text-[var(--text-secondary)]">
                      {[
                        bp.business_name,
                        bp.business_email,
                        bp.business_phone ? `Phone: ${bp.business_phone}` : "",
                        bp.tax_id ? `EIN: ${bp.tax_id}` : "",
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </p>
                  )}
                  {(bp.payment_method || bp.bank_name || bp.routing_number || bp.bank_account_number || bp.payment_link) && (
                    <p className="text-[var(--text-secondary)]">
                      {[
                        bp.payment_method,
                        bp.bank_name,
                        bp.routing_number ? `ABA: ${bp.routing_number}` : "",
                        bp.bank_account_number ? `Acct: ${bp.bank_account_number}` : "",
                        bp.payment_link,
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </p>
                  )}
                  {bp.connected_smtp_names.length > 0 && (
                    <p className="text-[var(--text-primary)]">
                      <strong>Connected SMTPs:</strong> {bp.connected_smtp_names.join(", ")}
                    </p>
                  )}
                </div>
                <div className="flex flex-wrap gap-2 border-t border-[var(--border-color)] pt-2.5">
                  <button
                    type="button"
                    onClick={() => handleStartEditBilling(bp)}
                    className="min-h-[34px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1 text-xs font-medium text-[var(--text-primary)] hover:opacity-90"
                  >
                    Edit billing
                  </button>
                  <button
                    type="button"
                    disabled={deletingBillingId === bp.id}
                    onClick={() => handleDeleteBillingProfile(bp)}
                    className="min-h-[34px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1 text-xs font-medium text-[var(--danger)] hover:bg-[var(--danger-bg)] disabled:opacity-50"
                  >
                    Delete
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}

        <form onSubmit={handleSaveBillingProfile} noValidate className="space-y-4 border-t border-[var(--border-color)] pt-4">
          <h3 className="text-sm font-semibold text-[var(--text-primary)]">
            {editingBillingId ? "Edit US Billing Profile" : "Add US Billing Profile (all fields optional)"}
          </h3>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div>
              <label htmlFor="bp-profile-name" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                Profile label (optional)
              </label>
              <input
                id="bp-profile-name"
                type="text"
                value={billingForm.profile_name}
                onChange={(e) => setBillingForm((p) => ({ ...p, profile_name: e.target.value }))}
                placeholder="NorthStar LLC — US Billing"
                className="mn-input"
              />
            </div>
            <div>
              <label htmlFor="bp-tax-label" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                Default tax label
              </label>
              <input
                id="bp-tax-label"
                type="text"
                value={billingForm.default_tax_label}
                onChange={(e) => setBillingForm((p) => ({ ...p, default_tax_label: e.target.value }))}
                placeholder="Sales Tax"
                className="mn-input"
              />
            </div>
            <div>
              <label htmlFor="bp-name" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                Company / Business legal name
              </label>
              <input
                id="bp-name"
                type="text"
                value={billingForm.business_name}
                onChange={(e) => setBillingForm((p) => ({ ...p, business_name: e.target.value }))}
                placeholder="NorthStar Cloud Inc."
                className="mn-input"
              />
            </div>
            <div>
              <label htmlFor="bp-email" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                Billing reply-to / email
              </label>
              <input
                id="bp-email"
                type="email"
                value={billingForm.business_email}
                onChange={(e) => setBillingForm((p) => ({ ...p, business_email: e.target.value }))}
                placeholder="billing@northstarcloud.com"
                className="mn-input"
              />
            </div>
            <div>
              <label htmlFor="bp-phone" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                Phone number (optional)
              </label>
              <input
                id="bp-phone"
                type="text"
                value={billingForm.business_phone}
                onChange={(e) => setBillingForm((p) => ({ ...p, business_phone: e.target.value }))}
                placeholder="+1 (415) 555-0192"
                className="mn-input"
              />
            </div>
            <div>
              <label htmlFor="bp-tax-id" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                Federal EIN / Tax ID
              </label>
              <input
                id="bp-tax-id"
                type="text"
                value={billingForm.tax_id}
                onChange={(e) => setBillingForm((p) => ({ ...p, tax_id: e.target.value }))}
                placeholder="84-1234567"
                className="mn-input"
              />
            </div>
            <div className="md:col-span-2">
              <label htmlFor="bp-address" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                US Business address (Street, City, State ZIP)
              </label>
              <textarea
                id="bp-address"
                rows={2}
                value={billingForm.business_address}
                onChange={(e) => setBillingForm((p) => ({ ...p, business_address: e.target.value }))}
                placeholder={"548 Market St, Suite 42000\nSan Francisco, CA 94104"}
                className="mn-input text-sm"
              />
            </div>
            <div>
              <label htmlFor="bp-method" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                Accepted payment methods
              </label>
              <input
                id="bp-method"
                type="text"
                value={billingForm.payment_method}
                onChange={(e) => setBillingForm((p) => ({ ...p, payment_method: e.target.value }))}
                placeholder="ACH / Wire Transfer / Check / Card"
                className="mn-input"
              />
            </div>
            <div>
              <label htmlFor="bp-bank" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                US Bank name
              </label>
              <input
                id="bp-bank"
                type="text"
                value={billingForm.bank_name}
                onChange={(e) => setBillingForm((p) => ({ ...p, bank_name: e.target.value }))}
                placeholder="Chase Bank"
                className="mn-input"
              />
            </div>
            <div>
              <label htmlFor="bp-routing" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                ABA Routing number
              </label>
              <input
                id="bp-routing"
                type="text"
                value={billingForm.routing_number}
                onChange={(e) => setBillingForm((p) => ({ ...p, routing_number: e.target.value }))}
                placeholder="021000021"
                className="mn-input"
              />
            </div>
            <div>
              <label htmlFor="bp-acct" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                Bank account number
              </label>
              <input
                id="bp-acct"
                type="text"
                value={billingForm.bank_account_number}
                onChange={(e) => setBillingForm((p) => ({ ...p, bank_account_number: e.target.value }))}
                placeholder="1234567890"
                className="mn-input"
              />
            </div>
            <div>
              <label htmlFor="bp-swift" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                SWIFT / BIC (optional for international wires)
              </label>
              <input
                id="bp-swift"
                type="text"
                value={billingForm.swift_code}
                onChange={(e) => setBillingForm((p) => ({ ...p, swift_code: e.target.value }))}
                placeholder="CHASUS33"
                className="mn-input"
              />
            </div>
            <div>
              <label htmlFor="bp-link" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                Payment URL / Zelle ID
              </label>
              <input
                id="bp-link"
                type="text"
                value={billingForm.payment_link}
                onChange={(e) => setBillingForm((p) => ({ ...p, payment_link: e.target.value }))}
                placeholder="https://pay.northstarcloud.com"
                className="mn-input"
              />
            </div>
            <div className="md:col-span-2">
              <label htmlFor="bp-instr" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
                Remittance / Payment instructions
              </label>
              <textarea
                id="bp-instr"
                rows={2}
                value={billingForm.payment_instructions}
                onChange={(e) => setBillingForm((p) => ({ ...p, payment_instructions: e.target.value }))}
                placeholder="Please reference your invoice number on ACH/wire memo. Make checks payable to NorthStar Cloud Inc."
                className="mn-input text-sm"
              />
            </div>
          </div>

          {accounts.length > 0 && (
            <div className="space-y-2 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3">
              <p className="text-xs font-semibold text-[var(--text-primary)]">
                Connect to SMTP accounts:
              </p>
              <div className="flex flex-wrap gap-3">
                {accounts.map((acct) => (
                  <label
                    key={acct.id}
                    className="inline-flex cursor-pointer items-center gap-2 text-xs text-[var(--text-primary)]"
                  >
                    <input
                      type="checkbox"
                      checked={billingForm.smtp_account_ids.includes(acct.id)}
                      onChange={() => handleToggleBillingSmtp(acct.id)}
                      className="h-4 w-4 accent-[var(--accent)]"
                    />
                    <span>
                      {acct.name} ({acct.sender_email})
                    </span>
                  </label>
                ))}
              </div>
            </div>
          )}

          <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-[var(--text-primary)]">
            <input
              type="checkbox"
              checked={billingForm.is_default}
              onChange={(e) => setBillingForm((p) => ({ ...p, is_default: e.target.checked }))}
              className="h-4 w-4 accent-[var(--accent)]"
            />
            <span>Set as default US billing profile</span>
          </label>

          <div className="flex flex-wrap gap-3 pt-2">
            <button
              type="submit"
              disabled={savingBilling}
              className="min-h-[44px] rounded-lg bg-[var(--accent)] px-5 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
            >
              {savingBilling
                ? "Saving…"
                : editingBillingId
                ? "Save billing profile"
                : "Create US billing profile"}
            </button>
          </div>
        </form>
      </section>

      {/* CSV Upload of SMTP accounts */}
      <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5 sm:p-6">
        <h2 className="text-base font-semibold text-[var(--text-primary)]">
          Import SMTP accounts from CSV
        </h2>
        <p className="mt-1 text-xs text-[var(--text-secondary)]">
          Required columns: <code>name, provider, host, port, tls, username, password, from_email</code>.
          Optional pool &amp; rate columns: <code>from_name, max_limit (or daily_limit), per_minute_limit, client_key</code>.
          Optional US business &amp; TFN columns (blank/default if omitted):{" "}
          <code>tfn, business_name, business_email, business_address, business_ein, bank_name, bank_account, bank_routing, payment_url, payment_instructions</code>.
          All passwords are encrypted at rest during import.
        </p>

        <form onSubmit={handleImportCsv} className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-end">
          <div className="min-w-0 flex-1">
            <label htmlFor="smtp-csv-file" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              SMTP accounts CSV file
            </label>
            <input
              id="smtp-csv-file"
              type="file"
              accept=".csv,text/csv"
              onChange={(e) => setCsvFile(e.target.files?.[0] || null)}
              className="mn-input text-sm"
            />
          </div>
          <button
            type="submit"
            disabled={importingCsv || !csvFile}
            className="min-h-[42px] shrink-0 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] hover:opacity-90 disabled:opacity-50"
          >
            {importingCsv ? "Importing…" : "Upload accounts CSV"}
          </button>
        </form>

        {csvResult && (
          <div className="mt-4 space-y-2 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-xs">
            <p className="font-medium text-[var(--text-primary)]">
              Imported: <strong>{csvResult.imported_count}</strong> · Rejected:{" "}
              <strong>{csvResult.rejected_count}</strong>
            </p>
            {csvResult.rejected_count > 0 && (
              <div className="space-y-2">
                <a
                  href={`/api/smtp-accounts/imports/${csvResult.import_batch_id}/rejected.csv`}
                  className="inline-block font-semibold text-[var(--accent)] underline"
                >
                  Download rejected account rows ({csvResult.rejected_count})
                </a>
                <ul className="space-y-1 text-[var(--danger)]">
                  {csvResult.rejected_preview.map((r) => (
                    <li key={r.row_number}>
                      Row {r.row_number}: {r.errors.map((e) => e.message).join(" ")}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </section>

      {/* Audit Log */}
      <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5 sm:p-6">
        <h2 className="text-base font-semibold text-[var(--text-primary)]">
          SMTP account audit log
        </h2>
        {auditLogs.length === 0 ? (
          <p className="mt-2 text-xs text-[var(--text-secondary)]">No account events recorded yet.</p>
        ) : (
          <ul className="mt-3 max-h-60 space-y-2 overflow-y-auto text-xs">
            {auditLogs.map((log) => (
              <li
                key={log.id}
                className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-2.5"
              >
                <div className="flex flex-wrap justify-between gap-2">
                  <span className="font-semibold text-[var(--text-primary)]">
                    {log.action} · {log.account_label}
                  </span>
                  <span className="text-[var(--text-secondary)]">{formatDateTime(log.created_at)}</span>
                </div>
                {log.detail && <p className="mt-0.5 text-[var(--text-secondary)]">{log.detail}</p>}
              </li>
            ))}
          </ul>
        )}
      </section>

      <ThemeToggle />
    </div>
  );
}
