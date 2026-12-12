"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { StatusBadge } from "@/components/StatusBadge";
import { TruncatedText } from "@/components/TruncatedText";
import { useAuth } from "@/components/AuthProvider";
import { FblSignalsCard } from "@/components/FblSignalsCard";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type {
  DeliverabilitySummary,
  ImapSecurityMode,
  SeedProvider,
} from "@/lib/types";

const PROVIDER_IMAP_PRESETS: Record<
  SeedProvider,
  { host: string; port: number; security: ImapSecurityMode; hint: string }
> = {
  GMAIL: {
    host: "imap.gmail.com",
    port: 993,
    security: "SSL_TLS",
    hint: "Use a Google App Password (16 characters) with IMAP enabled.",
  },
  OUTLOOK: {
    host: "outlook.office365.com",
    port: 993,
    security: "SSL_TLS",
    hint: "Enable IMAP in Outlook.com settings and use an app password if MFA is on.",
  },
  YAHOO: {
    host: "imap.mail.yahoo.com",
    port: 993,
    security: "SSL_TLS",
    hint: "Generate an app password under Yahoo Account Security.",
  },
  OTHER: {
    host: "",
    port: 993,
    security: "SSL_TLS",
    hint: "Enter your mail provider's IMAP host and credentials.",
  },
};

function explainAuthControl(name: "SPF" | "DKIM" | "DMARC", status: string, raw: Record<string, unknown>): string {
  const section = (raw[name.toLowerCase()] as Record<string, unknown> | undefined) || {};
  if (typeof section.note === "string" && section.note) {
    return section.note;
  }
  if (status === "PASS") {
    return `${name} passed verification.`;
  }
  if (status === "MISSING") {
    return `${name} record or signature was not found. Publish it in your domain DNS to improve receiver trust.`;
  }
  if (status === "FAIL") {
    return `${name} failed verification. Check that your SMTP server and DNS record match your From domain.`;
  }
  return `${name} could not be checked cleanly. Verify DNS connectivity or try a live seed check.`;
}

export default function DeliverabilityPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "superadmin";
  const [summary, setSummary] = useState<DeliverabilitySummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  // Run controls
  const [dkimSelector, setDkimSelector] = useState("");
  const [ipOverride, setIpOverride] = useState("");
  const [runningChecks, setRunningChecks] = useState(false);
  const [runningInboxTest, setRunningInboxTest] = useState(false);
  const [pollingBounces, setPollingBounces] = useState(false);

  // Seed mailbox form
  const [showSeedForm, setShowSeedForm] = useState(false);
  const [seedProvider, setSeedProvider] = useState<SeedProvider>("GMAIL");
  const [seedEmail, setSeedEmail] = useState("");
  const [seedHost, setSeedHost] = useState(PROVIDER_IMAP_PRESETS.GMAIL.host);
  const [seedPort, setSeedPort] = useState("993");
  const [seedSecurity, setSeedSecurity] = useState<ImapSecurityMode>("SSL_TLS");
  const [seedUsername, setSeedUsername] = useState("");
  const [seedPassword, setSeedPassword] = useState("");
  const [seedSpamFolder, setSeedSpamFolder] = useState("");
  const [savingSeed, setSavingSeed] = useState(false);
  const [testingSeedId, setTestingSeedId] = useState<string | null>(null);

  // Bounce mailbox form
  const [showBounceForm, setShowBounceForm] = useState(false);
  const [bounceEmail, setBounceEmail] = useState("");
  const [bounceHost, setBounceHost] = useState("");
  const [bouncePort, setBouncePort] = useState("993");
  const [bounceSecurity, setBounceSecurity] = useState<ImapSecurityMode>("SSL_TLS");
  const [bounceUsername, setBounceUsername] = useState("");
  const [bouncePassword, setBouncePassword] = useState("");
  const [bounceFolder, setBounceFolder] = useState("INBOX");
  const [bounceVerp, setBounceVerp] = useState(false);
  const [savingBounce, setSavingBounce] = useState(false);
  const [testingBounce, setTestingBounce] = useState(false);

  const loadSummary = useCallback(async () => {
    try {
      const data = await api.getDeliverabilitySummary();
      setSummary(data);
      const bm = data.bounce_mailbox;
      if (bm.is_configured || bm.email_address) {
        setBounceEmail(bm.email_address);
        setBounceHost(bm.imap_host);
        setBouncePort(String(bm.imap_port || 993));
        setBounceSecurity(bm.security_mode);
        setBounceUsername(bm.username);
        setBounceFolder(bm.folder || "INBOX");
        setBounceVerp(bm.use_verp);
      }
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load deliverability summary.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadSummary();
  }, [loadSummary]);

  const handleRunChecks = async () => {
    if (runningChecks) return;
    setRunningChecks(true);
    setNotice(null);
    setError(null);
    try {
      const updated = await api.runDeliverabilityChecks({
        dkim_selector: dkimSelector.trim() || undefined,
        run_live_auth: true,
        ip_override: ipOverride.trim() || undefined,
      });
      setSummary(updated);
      setNotice({
        ok: true,
        text: `Completed authentication and blocklist checks for ${updated.domain || "your domain"}.`,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not run deliverability checks.");
    } finally {
      setRunningChecks(false);
    }
  };

  const handleRunInboxTest = async () => {
    if (runningInboxTest) return;
    setRunningInboxTest(true);
    setNotice(null);
    setError(null);
    try {
      const updated = await api.runInboxPlacementTest(20);
      setSummary(updated);
      setNotice({
        ok: true,
        text: `Seed inbox placement test finished across ${updated.inbox_tests.length} mailbox(es).`,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Inbox placement test failed.");
    } finally {
      setRunningInboxTest(false);
    }
  };

  const handlePollBounces = async () => {
    if (pollingBounces) return;
    setPollingBounces(true);
    setNotice(null);
    setError(null);
    try {
      const res = await api.pollBouncesNow();
      await loadSummary();
      setNotice({
        ok: true,
        text: `Scanned ${res.scanned} message(s) in bounce mailbox; matched ${res.matched} bounced email job(s).`,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Bounce mailbox poll failed.");
    } finally {
      setPollingBounces(false);
    }
  };

  const handleProviderChange = (prov: SeedProvider) => {
    setSeedProvider(prov);
    const preset = PROVIDER_IMAP_PRESETS[prov];
    setSeedHost(preset.host);
    setSeedPort(String(preset.port));
    setSeedSecurity(preset.security);
  };

  const handleAddSeed = async (e: React.FormEvent) => {
    e.preventDefault();
    if (savingSeed) return;
    setSavingSeed(true);
    setError(null);
    setNotice(null);
    try {
      await api.addSeedMailbox({
        provider: seedProvider,
        email_address: seedEmail.trim(),
        imap_host: seedHost.trim(),
        imap_port: Number(seedPort) || 993,
        security_mode: seedSecurity,
        username: (seedUsername || seedEmail).trim(),
        password: seedPassword,
        spam_folder: seedSpamFolder.trim() || undefined,
      });
      setSeedEmail("");
      setSeedUsername("");
      setSeedPassword("");
      setSeedSpamFolder("");
      setShowSeedForm(false);
      await loadSummary();
      setNotice({ ok: true, text: "Seed mailbox added (IMAP password encrypted at rest)." });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save seed mailbox.");
    } finally {
      setSavingSeed(false);
    }
  };

  const handleTestSeed = async (seedId: string) => {
    setTestingSeedId(seedId);
    setNotice(null);
    setError(null);
    try {
      const res = await api.testSeedMailbox(seedId);
      setNotice({ ok: res.success, text: res.message });
      await loadSummary();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Seed IMAP test failed.");
    } finally {
      setTestingSeedId(null);
    }
  };

  const handleDeleteSeed = async (seedId: string) => {
    setError(null);
    try {
      await api.deleteSeedMailbox(seedId);
      await loadSummary();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove seed mailbox.");
    }
  };

  const handleSaveBounceMailbox = async (e: React.FormEvent) => {
    e.preventDefault();
    if (savingBounce) return;
    setSavingBounce(true);
    setError(null);
    setNotice(null);
    try {
      await api.saveBounceMailbox({
        email_address: bounceEmail.trim(),
        imap_host: bounceHost.trim(),
        imap_port: Number(bouncePort) || 993,
        security_mode: bounceSecurity,
        username: (bounceUsername || bounceEmail).trim(),
        password: bouncePassword || undefined,
        folder: bounceFolder.trim() || "INBOX",
        use_verp: bounceVerp,
      });
      setBouncePassword("");
      setShowBounceForm(false);
      await loadSummary();
      setNotice({ ok: true, text: "Bounce mailbox settings saved (IMAP password encrypted at rest)." });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save bounce mailbox.");
    } finally {
      setSavingBounce(false);
    }
  };

  const handleTestBounceMailbox = async () => {
    if (testingBounce) return;
    setTestingBounce(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.testBounceMailbox();
      setNotice({ ok: res.success, text: res.message });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Bounce mailbox connection test failed.");
    } finally {
      setTestingBounce(false);
    }
  };

  const auth = summary?.preferred_auth || null;
  const risk = summary?.risk || null;

  return (
    <div className="space-y-6">
      {/* Header + overall Risk Badge + Primary Actions */}
      <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-bold tracking-tight text-[var(--text-primary)]">
              Deliverability
            </h1>
            {risk && <StatusBadge status={risk.level} />}
          </div>
          <p className="text-sm text-[var(--text-secondary)]">
            Inspect domain authentication, blocklists, seed inbox placement, and captured bounces
            {summary?.domain ? ` for ${summary.domain}` : ""}.
          </p>
        </div>

        <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
          <button
            type="button"
            disabled={runningInboxTest || !summary || summary.seed_mailboxes.length === 0}
            onClick={handleRunInboxTest}
            className="min-h-[44px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {runningInboxTest ? "Testing seed inboxes…" : "Run inbox test"}
          </button>
          <button
            type="button"
            disabled={runningChecks || !summary?.domain}
            onClick={handleRunChecks}
            className="min-h-[44px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {runningChecks ? "Running checks…" : "Run checks"}
          </button>
        </div>
      </div>

      {!loading && !summary?.domain && (
        <div className="rounded-xl border border-[var(--warning)] bg-[var(--warning-bg)] p-4 text-sm text-[var(--warning)]">
          Configure your sender email and SMTP server in{" "}
          <Link href="/settings" className="font-semibold underline">
            SMTP Settings
          </Link>{" "}
          before running domain deliverability checks.
        </div>
      )}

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
          className={`rounded-xl border p-4 text-sm ${
            notice.ok
              ? "border-[var(--success)] bg-[var(--success-bg)] text-[var(--success)]"
              : "border-[var(--danger)] bg-[var(--danger-bg)] text-[var(--danger)]"
          }`}
        >
          {notice.text}
        </div>
      )}

      {/* Risk Estimate Card (clearly separated from observable facts) */}
      {risk && (
        <section
          aria-labelledby="risk-heading"
          className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5"
        >
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h2 id="risk-heading" className="text-base font-semibold text-[var(--text-primary)]">
                Risk estimate &amp; recommended fixes
              </h2>
              <p className="text-xs text-[var(--text-secondary)]">{risk.disclaimer}</p>
            </div>
            <span className="text-xs text-[var(--text-secondary)]">
              Evaluated {formatDateTime(risk.evaluated_at)}
            </span>
          </div>

          {risk.signals.length === 0 ? (
            <p className="mt-3 text-sm text-[var(--text-secondary)]">
              No risk signals recorded yet. Run checks to gather observable evidence.
            </p>
          ) : (
            <ul className="mt-4 space-y-2.5">
              {risk.signals.map((sig, idx) => (
                <li
                  key={idx}
                  className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3.5 text-sm"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-[var(--text-primary)]">
                      {sig.observation}
                    </span>
                    <StatusBadge status={sig.severity} />
                  </div>
                  <p className="mt-1 text-xs text-[var(--text-secondary)]">
                    <strong className="text-[var(--text-primary)]">Recommended fix:</strong> {sig.fix}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {/* Main 2-column grid of observable facts */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* 1. Authentication Card */}
        <section
          aria-labelledby="auth-heading"
          className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5"
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 id="auth-heading" className="text-base font-semibold text-[var(--text-primary)]">
                Authentication (SPF, DKIM, DMARC)
              </h2>
              <p className="text-xs text-[var(--text-secondary)]">
                {auth
                  ? auth.source === "live"
                    ? `Observable live Authentication-Results via IMAP (${formatDateTime(auth.created_at)})`
                    : `DNS record check only (${formatDateTime(auth.created_at)}) — add a seed mailbox to verify live alignment`
                  : "No authentication check recorded yet."}
              </p>
            </div>
            {auth && <StatusBadge status={auth.alignment} />}
          </div>

          {/* Optional inputs for selector / IP */}
          <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label
                htmlFor="dkim-selector-input"
                className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
              >
                DKIM selector (optional)
              </label>
              <input
                id="dkim-selector-input"
                type="text"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                placeholder="e.g. default, s1, google"
                value={dkimSelector}
                onChange={(e) => setDkimSelector(e.target.value)}
                className="mn-input text-sm"
              />
            </div>
            <div>
              <label
                htmlFor="ip-override-input"
                className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
              >
                Delivery IPv4 override (optional)
              </label>
              <input
                id="ip-override-input"
                type="text"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                placeholder="Public IP for blocklist check"
                value={ipOverride}
                onChange={(e) => setIpOverride(e.target.value)}
                className="mn-input text-sm"
              />
            </div>
          </div>

          {auth ? (
            <div className="mt-4 space-y-3">
              {(
                [
                  { label: "SPF", status: auth.spf, aligned: auth.spf_aligned },
                  { label: "DKIM", status: auth.dkim, aligned: auth.dkim_aligned },
                  { label: "DMARC", status: auth.dmarc, aligned: null },
                ] as const
              ).map((item) => (
                <div
                  key={item.label}
                  className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-sm"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-[var(--text-primary)]">{item.label}</span>
                    <div className="flex items-center gap-2">
                      {item.aligned !== null && (
                        <span className="text-xs text-[var(--text-secondary)]">
                          {item.aligned ? "Aligned" : "Not aligned"}
                        </span>
                      )}
                      <StatusBadge status={item.status} />
                    </div>
                  </div>
                  <p className="mt-1.5 text-xs text-[var(--text-secondary)]">
                    {explainAuthControl(item.label, item.status, auth.raw)}
                  </p>
                </div>
              ))}
            </div>
          ) : (
            <p className="mt-4 rounded-lg border border-dashed border-[var(--border-color)] p-4 text-sm text-[var(--text-secondary)]">
              Click <strong>Run checks</strong> to inspect SPF, DKIM, and DMARC records for your domain.
            </p>
          )}
        </section>

        {/* 2. Blocklists Card */}
        <section
          aria-labelledby="blocklists-heading"
          className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5"
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 id="blocklists-heading" className="text-base font-semibold text-[var(--text-primary)]">
                Blocklist lookups
              </h2>
              <p className="text-xs text-[var(--text-secondary)]">
                {summary && summary.blocklists.length > 0
                  ? `Observable DNSBL status (checked ${formatDateTime(summary.blocklists[0].created_at)})`
                  : "Checks Spamhaus ZEN/DBL, Barracuda BRBL, SpamCop, and SURBL."}
              </p>
            </div>
          </div>

          {!summary || summary.blocklists.length === 0 ? (
            <p className="mt-4 rounded-lg border border-dashed border-[var(--border-color)] p-4 text-sm text-[var(--text-secondary)]">
              No blocklist checks run yet. Click <strong>Run checks</strong> above to query DNSBLs.
            </p>
          ) : (
            <ul className="mt-4 space-y-2.5">
              {summary.blocklists.map((bl) => (
                <li
                  key={bl.id}
                  className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-sm"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="min-w-0">
                      <p className="font-semibold text-[var(--text-primary)]">{bl.list_name}</p>
                      <p className="text-xs text-[var(--text-secondary)]">
                        {bl.target_type.toUpperCase()}: {bl.target}
                      </p>
                    </div>
                    <StatusBadge status={bl.status} />
                  </div>
                  {bl.response_text && (
                    <p className="mt-1.5 text-xs text-[var(--text-secondary)]">{bl.response_text}</p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>

        {/* 3. Seed Inbox Placement Card */}
        <section
          aria-labelledby="inbox-heading"
          className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5"
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 id="inbox-heading" className="text-base font-semibold text-[var(--text-primary)]">
                Seed inbox placement
              </h2>
              <p className="text-xs text-[var(--text-secondary)]">
                Seed test indication only — not proof of placement for real recipients.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setShowSeedForm((prev) => !prev)}
              className="min-h-[38px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3 py-1.5 text-xs font-semibold text-[var(--text-primary)]"
            >
              {showSeedForm ? "Hide form" : "+ Add seed mailbox"}
            </button>
          </div>

          {showSeedForm && (
            <form
              onSubmit={handleAddSeed}
              className="mt-4 space-y-3 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-4 text-sm"
            >
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label htmlFor="seed-provider" className="mb-1 block text-xs font-medium">
                    Provider
                  </label>
                  <select
                    id="seed-provider"
                    value={seedProvider}
                    onChange={(e) => handleProviderChange(e.target.value as SeedProvider)}
                    className="mn-select text-sm"
                  >
                    <option value="GMAIL">Gmail</option>
                    <option value="OUTLOOK">Outlook / Hotmail</option>
                    <option value="YAHOO">Yahoo Mail</option>
                    <option value="OTHER">Other IMAP</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="seed-email" className="mb-1 block text-xs font-medium">
                    Seed email address *
                  </label>
                  <input
                    id="seed-email"
                    type="email"
                    required
                    value={seedEmail}
                    onChange={(e) => setSeedEmail(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>
                <div>
                  <label htmlFor="seed-host" className="mb-1 block text-xs font-medium">
                    IMAP host *
                  </label>
                  <input
                    id="seed-host"
                    type="text"
                    required
                    value={seedHost}
                    onChange={(e) => setSeedHost(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>
                <div>
                  <label htmlFor="seed-port" className="mb-1 block text-xs font-medium">
                    IMAP port *
                  </label>
                  <input
                    id="seed-port"
                    type="text"
                    inputMode="numeric"
                    required
                    value={seedPort}
                    onChange={(e) => setSeedPort(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>
                <div>
                  <label htmlFor="seed-username" className="mb-1 block text-xs font-medium">
                    IMAP username *
                  </label>
                  <input
                    id="seed-username"
                    type="text"
                    required
                    placeholder={seedEmail || "Same as email"}
                    value={seedUsername}
                    onChange={(e) => setSeedUsername(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>
                <div>
                  <label htmlFor="seed-password" className="mb-1 block text-xs font-medium">
                    App password / IMAP password *
                  </label>
                  <input
                    id="seed-password"
                    type="password"
                    required
                    value={seedPassword}
                    onChange={(e) => setSeedPassword(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>
                <div>
                  <label htmlFor="seed-security" className="mb-1 block text-xs font-medium">
                    Security
                  </label>
                  <select
                    id="seed-security"
                    value={seedSecurity}
                    onChange={(e) => setSeedSecurity(e.target.value as ImapSecurityMode)}
                    className="mn-select text-sm"
                  >
                    <option value="SSL_TLS">SSL/TLS (993)</option>
                    <option value="STARTTLS">STARTTLS (143)</option>
                    <option value="NONE">None</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="seed-spam" className="mb-1 block text-xs font-medium">
                    Spam folder override (optional)
                  </label>
                  <input
                    id="seed-spam"
                    type="text"
                    placeholder="Auto-detected if blank"
                    value={seedSpamFolder}
                    onChange={(e) => setSeedSpamFolder(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>
              </div>
              <p className="text-xs text-[var(--text-secondary)]">
                {PROVIDER_IMAP_PRESETS[seedProvider].hint}
              </p>
              <button
                type="submit"
                disabled={savingSeed}
                className="min-h-[44px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] disabled:opacity-50"
              >
                {savingSeed ? "Saving…" : "Save seed mailbox"}
              </button>
            </form>
          )}

          {/* Latest inbox test results */}
          {summary && summary.inbox_tests.length > 0 ? (
            <ul className="mt-4 space-y-2.5">
              {summary.inbox_tests.map((test) => (
                <li
                  key={test.id}
                  className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-sm"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="min-w-0">
                      <p className="font-semibold text-[var(--text-primary)]">{test.provider}</p>
                      <TruncatedText
                        text={test.seed_address}
                        className="text-xs text-[var(--text-secondary)]"
                      />
                    </div>
                    <StatusBadge status={test.placement} />
                  </div>
                  <p className="mt-1.5 text-xs text-[var(--text-secondary)]">
                    {test.placement === "INBOX" &&
                      `Landed in ${test.folder_found || "INBOX"} at ${formatDateTime(test.created_at)} (seed indication only).`}
                    {test.placement === "SPAM" &&
                      `Landed in ${test.folder_found || "Spam/Junk"} at ${formatDateTime(test.created_at)}. Check SPF/DKIM/DMARC alignment and content.`}
                    {test.placement === "NOT_FOUND" &&
                      `Not found in INBOX or Spam within the wait window (${formatDateTime(test.created_at)}).`}
                    {test.placement === "ERROR" &&
                      (test.error_detail || "Could not complete seed inbox check.")}
                  </p>
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-4 rounded-lg border border-dashed border-[var(--border-color)] p-4 text-sm text-[var(--text-secondary)]">
              Register Gmail, Outlook, or Yahoo seed mailboxes you own, then click{" "}
              <strong>Run inbox test</strong>.
            </p>
          )}

          {/* Registered seed mailboxes list */}
          {summary && summary.seed_mailboxes.length > 0 && (
            <div className="mt-4 border-t border-[var(--border-color)] pt-3">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-[var(--text-secondary)]">
                Registered seed mailboxes ({summary.seed_mailboxes.length})
              </h3>
              <ul className="mt-2 space-y-2">
                {summary.seed_mailboxes.map((s) => (
                  <li
                    key={s.id}
                    className="flex flex-col gap-2 rounded-lg border border-[var(--border-color)] p-2.5 text-xs sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="min-w-0">
                      <span className="font-semibold text-[var(--text-primary)]">
                        {s.provider}
                      </span>{" "}
                      · <TruncatedText text={s.email_address} className="inline text-[var(--text-secondary)]" />
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      <button
                        type="button"
                        disabled={testingSeedId === s.id}
                        onClick={() => handleTestSeed(s.id)}
                        className="min-h-[34px] rounded border border-[var(--border-color)] px-2.5 py-1 font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
                      >
                        {testingSeedId === s.id ? "Testing…" : "Test IMAP"}
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDeleteSeed(s.id)}
                        className="min-h-[34px] rounded border border-[var(--border-color)] px-2.5 py-1 font-medium text-[var(--danger)] hover:bg-[var(--danger-bg)]"
                      >
                        Remove
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>

        {/* 4. Bounce Capture Card */}
        <section
          aria-labelledby="bounces-heading"
          className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5"
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 id="bounces-heading" className="text-base font-semibold text-[var(--text-primary)]">
                Bounced emails (IMAP DSN capture)
              </h2>
              <p className="text-xs text-[var(--text-secondary)]">
                {summary?.bounce_mailbox.is_configured
                  ? `Polling ${summary.bounce_mailbox.email_address || summary.bounce_mailbox.username} (${summary.bounce_mailbox.last_polled_at ? `last polled ${formatDateTime(summary.bounce_mailbox.last_polled_at)}` : "not polled yet"})`
                  : "Configure an IMAP bounce mailbox to capture delayed NDRs (RFC 3464)."}
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => setShowBounceForm((prev) => !prev)}
                className="min-h-[38px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3 py-1.5 text-xs font-semibold text-[var(--text-primary)]"
              >
                {showBounceForm ? "Hide config" : "Configure IMAP"}
              </button>
              <button
                type="button"
                disabled={pollingBounces || !summary?.bounce_mailbox.is_configured}
                onClick={handlePollBounces}
                className="min-h-[38px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1.5 text-xs font-semibold text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] disabled:opacity-50"
              >
                {pollingBounces ? "Polling…" : "Poll bounces"}
              </button>
            </div>
          </div>

          {showBounceForm && (
            <form
              onSubmit={handleSaveBounceMailbox}
              className="mt-4 space-y-3 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-4 text-sm"
            >
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label htmlFor="bm-email" className="mb-1 block text-xs font-medium">
                    Bounce email address *
                  </label>
                  <input
                    id="bm-email"
                    type="email"
                    required
                    value={bounceEmail}
                    onChange={(e) => setBounceEmail(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>
                <div>
                  <label htmlFor="bm-host" className="mb-1 block text-xs font-medium">
                    IMAP host *
                  </label>
                  <input
                    id="bm-host"
                    type="text"
                    required
                    value={bounceHost}
                    onChange={(e) => setBounceHost(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>
                <div>
                  <label htmlFor="bm-port" className="mb-1 block text-xs font-medium">
                    IMAP port *
                  </label>
                  <input
                    id="bm-port"
                    type="text"
                    inputMode="numeric"
                    required
                    value={bouncePort}
                    onChange={(e) => setBouncePort(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>
                <div>
                  <label htmlFor="bm-security" className="mb-1 block text-xs font-medium">
                    Security
                  </label>
                  <select
                    id="bm-security"
                    value={bounceSecurity}
                    onChange={(e) => setBounceSecurity(e.target.value as ImapSecurityMode)}
                    className="mn-select text-sm"
                  >
                    <option value="SSL_TLS">SSL/TLS (993)</option>
                    <option value="STARTTLS">STARTTLS (143)</option>
                    <option value="NONE">None</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="bm-user" className="mb-1 block text-xs font-medium">
                    IMAP username *
                  </label>
                  <input
                    id="bm-user"
                    type="text"
                    required
                    value={bounceUsername}
                    onChange={(e) => setBounceUsername(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>
                <div>
                  <label htmlFor="bm-pass" className="mb-1 block text-xs font-medium">
                    IMAP password
                  </label>
                  <input
                    id="bm-pass"
                    type="password"
                    placeholder={summary?.bounce_mailbox.has_password ? "Leave blank to keep saved" : ""}
                    value={bouncePassword}
                    onChange={(e) => setBouncePassword(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>
                <div>
                  <label htmlFor="bm-folder" className="mb-1 block text-xs font-medium">
                    Folder
                  </label>
                  <input
                    id="bm-folder"
                    type="text"
                    value={bounceFolder}
                    onChange={(e) => setBounceFolder(e.target.value)}
                    className="mn-input text-sm"
                  />
                </div>
                <div className="flex items-center pt-5">
                  <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-[var(--text-primary)]">
                    <input
                      type="checkbox"
                      checked={bounceVerp}
                      onChange={(e) => setBounceVerp(e.target.checked)}
                    />
                    <span>Use +token envelope sender (VERP)</span>
                  </label>
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  type="submit"
                  disabled={savingBounce}
                  className="min-h-[44px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] disabled:opacity-50"
                >
                  {savingBounce ? "Saving…" : "Save bounce mailbox"}
                </button>
                <button
                  type="button"
                  disabled={testingBounce || !summary?.bounce_mailbox.is_configured}
                  onClick={handleTestBounceMailbox}
                  className="min-h-[44px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] disabled:opacity-50"
                >
                  {testingBounce ? "Testing…" : "Test IMAP"}
                </button>
              </div>
            </form>
          )}

          {!summary || summary.recent_bounces.length === 0 ? (
            <p className="mt-4 rounded-lg border border-dashed border-[var(--border-color)] p-4 text-sm text-[var(--text-secondary)]">
              No bounced jobs recorded yet.
            </p>
          ) : (
            <ul className="mt-4 space-y-2.5">
              {summary.recent_bounces.map((b) => (
                <li
                  key={b.id}
                  className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-sm"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="min-w-0">
                      <TruncatedText
                        text={b.recipient}
                        className="font-semibold text-[var(--text-primary)]"
                      />
                      <p className="text-xs text-[var(--text-secondary)]">
                        {b.order_number || "Email job"} · Code: {b.bounce_code || "—"} ·{" "}
                        {formatDateTime(b.bounced_at)}
                      </p>
                    </div>
                    <StatusBadge status={b.bounce_type || "BOUNCED"} />
                  </div>
                  {b.bounce_detail && (
                    <p className="mt-1.5 text-xs text-[var(--danger)]">{b.bounce_detail}</p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {isAdmin && <FblSignalsCard />}
    </div>
  );
}
