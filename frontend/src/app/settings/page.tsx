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
  BusinessProfile,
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

  const [bizProfile, setBizProfile] = useState<BusinessProfile>({
    business_name: "",
    business_email: "",
    business_gstin: "",
    payment_method: "",
    bank_name: "",
    bank_account_number: "",
    bank_ifsc: "",
    upi_id: "",
    payment_instructions: "",
  });
  const [savingBizProfile, setSavingBizProfile] = useState(false);

  const resetForm = useCallback((existingCount: number) => {
    setEditingId(null);
    setAccountName("");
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
    setFieldErrors({});
  }, []);

  const loadAll = useCallback(async () => {
    try {
      const [prov, accts, logs, bp] = await Promise.all([
        api.listSmtpProviders(),
        api.listSmtpAccounts(),
        api.listSmtpAccountAuditLogs(),
        api.getBusinessProfile(),
      ]);
      setProviders(prov);
      setAccounts(accts);
      setAuditLogs(logs);
      setBizProfile(bp);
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

  const handleSaveBusinessProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (savingBizProfile) return;
    setSavingBizProfile(true);
    try {
      const saved = await api.saveBusinessProfile(bizProfile);
      setBizProfile(saved);
      const msg = "Saved Business Profile & payment details for future invoice renders.";
      setBanner({ ok: true, text: msg });
      notifyToast("success", msg);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Could not save Business Profile.";
      setBanner({ ok: false, text: msg });
      notifyToast("error", msg);
    } finally {
      setSavingBizProfile(false);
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
      };
      const saved = editingId
        ? await api.updateSmtpAccount(editingId, payload)
        : await api.createSmtpAccount(payload);
      setBanner({
        ok: true,
        text: `${editingId ? "Updated" : "Saved"} SMTP account "${saved.name}" (${saved.sender_domain}). Passwords are stored encrypted and never returned.`,
      });
      const latest = await loadAll();
      resetForm(latest.length);
    } catch (err) {
      setBanner({
        ok: false,
        text: err instanceof Error ? err.message : "Could not save SMTP account.",
      });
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

      {/* Business Profile & Payment Details */}
      <form
        onSubmit={handleSaveBusinessProfile}
        className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5 sm:p-6"
      >
        <h2 className="text-base font-semibold text-[var(--text-primary)]">
          Business Profile &amp; Payment Details
        </h2>
        <p className="mt-1 text-xs text-[var(--text-secondary)]">
          Seller tax ID and bank/UPI fields stored once and injected into templates via{" "}
          <code>{"{{business_gstin}}"}</code>, <code>{"{{bank_name}}"}</code>,{" "}
          <code>{"{{bank_account_number}}"}</code>, <code>{"{{bank_ifsc}}"}</code>,{" "}
          <code>{"{{upi_id}}"}</code>, <code>{"{{payment_method}}"}</code>, and{" "}
          <code>{"{{payment_instructions}}"}</code>. Empty fields stay blank or collapse{" "}
          <code>data-mailnexa-optional</code> blocks.
        </p>

        <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-2">
          <div>
            <label htmlFor="bp-name" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Business name override (defaults to SMTP sender name)
            </label>
            <input
              id="bp-name"
              type="text"
              value={bizProfile.business_name}
              onChange={(e) => setBizProfile((p) => ({ ...p, business_name: e.target.value }))}
              placeholder="NorthStar Cloud Pvt Ltd"
              className="mn-input"
            />
          </div>
          <div>
            <label htmlFor="bp-email" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Business email override (defaults to SMTP sender email)
            </label>
            <input
              id="bp-email"
              type="email"
              value={bizProfile.business_email}
              onChange={(e) => setBizProfile((p) => ({ ...p, business_email: e.target.value }))}
              placeholder="billing@northstar.example"
              className="mn-input"
            />
          </div>
          <div>
            <label htmlFor="bp-gstin" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Business GSTIN / Tax ID
            </label>
            <input
              id="bp-gstin"
              type="text"
              value={bizProfile.business_gstin}
              onChange={(e) => setBizProfile((p) => ({ ...p, business_gstin: e.target.value }))}
              placeholder="29ABCDE1234F1Z5"
              className="mn-input"
            />
          </div>
          <div>
            <label htmlFor="bp-method" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Payment method
            </label>
            <input
              id="bp-method"
              type="text"
              value={bizProfile.payment_method}
              onChange={(e) => setBizProfile((p) => ({ ...p, payment_method: e.target.value }))}
              placeholder="Bank Transfer / NEFT / UPI"
              className="mn-input"
            />
          </div>
          <div>
            <label htmlFor="bp-bank" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Bank name
            </label>
            <input
              id="bp-bank"
              type="text"
              value={bizProfile.bank_name}
              onChange={(e) => setBizProfile((p) => ({ ...p, bank_name: e.target.value }))}
              placeholder="HDFC Bank"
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
              value={bizProfile.bank_account_number}
              onChange={(e) => setBizProfile((p) => ({ ...p, bank_account_number: e.target.value }))}
              placeholder="50200012345678"
              className="mn-input"
            />
          </div>
          <div>
            <label htmlFor="bp-ifsc" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Bank IFSC / Routing code
            </label>
            <input
              id="bp-ifsc"
              type="text"
              value={bizProfile.bank_ifsc}
              onChange={(e) => setBizProfile((p) => ({ ...p, bank_ifsc: e.target.value }))}
              placeholder="HDFC0001234"
              className="mn-input"
            />
          </div>
          <div>
            <label htmlFor="bp-upi" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              UPI ID
            </label>
            <input
              id="bp-upi"
              type="text"
              value={bizProfile.upi_id}
              onChange={(e) => setBizProfile((p) => ({ ...p, upi_id: e.target.value }))}
              placeholder="northstar@okhdfcbank"
              className="mn-input"
            />
          </div>
          <div className="md:col-span-2">
            <label htmlFor="bp-instr" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Payment instructions
            </label>
            <textarea
              id="bp-instr"
              rows={2}
              value={bizProfile.payment_instructions}
              onChange={(e) => setBizProfile((p) => ({ ...p, payment_instructions: e.target.value }))}
              placeholder="Quote invoice number as payment reference."
              className="mn-input text-sm"
            />
          </div>
        </div>

        <div className="mt-4 border-t border-[var(--border-color)] pt-4">
          <button
            type="submit"
            disabled={savingBizProfile}
            className="min-h-[44px] rounded-lg bg-[var(--accent)] px-5 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
          >
            {savingBizProfile ? "Saving…" : "Save business profile"}
          </button>
        </div>
      </form>

      {/* CSV Upload of SMTP accounts */}
      <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5 sm:p-6">
        <h2 className="text-base font-semibold text-[var(--text-primary)]">
          Import SMTP accounts from CSV
        </h2>
        <p className="mt-1 text-xs text-[var(--text-secondary)]">
          Required columns: <code>name, provider, host, port, tls, username, password, from_email, from_name, daily_limit, per_minute_limit</code>.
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
