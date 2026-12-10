"use client";

import { useCallback, useEffect, useState } from "react";
import { StatusBadge } from "./StatusBadge";
import { notifyToast } from "./ToastViewport";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { AuthGateCheck, DeliverabilitySignal } from "@/lib/types";

export function FblSignalsCard() {
  const [authGate, setAuthGate] = useState<AuthGateCheck | null>(null);
  const [signals, setSignals] = useState<DeliverabilitySignal[]>([]);
  const [provider, setProvider] = useState("google_postmaster");
  const [domain, setDomain] = useState("");
  const [signalType, setSignalType] = useState("spam_rate");
  const [spamRate, setSpamRate] = useState("");
  const [recipient, setRecipient] = useState("");
  const [summaryText, setSummaryText] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const loadData = useCallback(async () => {
    try {
      const [gate, sigs] = await Promise.all([
        api.getAuthGateStatus(),
        api.getFblSignals(25),
      ]);
      setAuthGate(gate);
      setSignals(sigs);
      if (!domain && gate.domains.length > 0) {
        setDomain(gate.domains[0].domain);
      }
    } catch {
      // ignore initial load hiccup
    }
  }, [domain]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleSubmitSignal = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting || !domain.trim()) return;
    setSubmitting(true);
    try {
      const res = await api.ingestFblSignal({
        provider,
        domain: domain.trim(),
        signal_type: signalType,
        spam_rate: spamRate.trim() ? Number(spamRate) : undefined,
        recipient: recipient.trim() || undefined,
        summary: summaryText.trim() || undefined,
      });
      notifyToast(
        "success",
        res.suppressed_addresses.length > 0
          ? `Signal logged and suppressed ${res.suppressed_addresses.join(", ")}.`
          : "Reputation/FBL signal logged."
      );
      setSpamRate("");
      setRecipient("");
      setSummaryText("");
      await loadData();
    } catch (err) {
      notifyToast("error", err instanceof Error ? err.message : "Failed to log signal.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-6">
      <section
        aria-labelledby="auth-gate-heading"
        className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 id="auth-gate-heading" className="text-base font-semibold text-[var(--text-primary)]">
              Tier 0 Authentication Dispatch Gate
            </h2>
            <p className="text-xs text-[var(--text-secondary)]">
              Sending batches require passing SPF, DKIM, and DMARC checks per domain before dispatch.
            </p>
          </div>
          {authGate && (
            <StatusBadge status={authGate.all_passed ? "PASS" : "FAIL"} />
          )}
        </div>

        {!authGate || authGate.domains.length === 0 ? (
          <p className="mt-3 text-sm text-[var(--text-secondary)]">
            No sending domains detected yet.
          </p>
        ) : (
          <ul className="mt-4 space-y-2.5">
            {authGate.domains.map((item) => (
              <li
                key={item.domain}
                className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-sm"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <strong className="text-[var(--text-primary)]">{item.domain}</strong>
                  <StatusBadge status={item.passed ? "PASS" : "FAIL"} />
                </div>
                <p className="mt-1 text-xs text-[var(--text-secondary)]">
                  SPF: {item.spf_status} · DKIM: {item.dkim_status} · DMARC: {item.dmarc_status} · Align:{" "}
                  {item.alignment_status}
                </p>
                {item.reasons.length > 0 && (
                  <p className="mt-1 text-xs text-[var(--danger)]">{item.reasons.join("; ")}</p>
                )}
                {item.recommended_fix && (
                  <p className="mt-1 text-xs text-[var(--text-secondary)]">{item.recommended_fix}</p>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section
        aria-labelledby="fbl-signals-heading"
        className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5"
      >
        <div>
          <h2 id="fbl-signals-heading" className="text-base font-semibold text-[var(--text-primary)]">
            Complaint &amp; Reputation Signals (ARF / Postmaster / SNDS)
          </h2>
          <p className="text-xs text-[var(--text-secondary)]">
            Complaints received via RFC 5965 ARF hooks or FBL/Postmaster feeds auto-suppress recipients.
          </p>
        </div>

        <form onSubmit={handleSubmitSignal} className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label htmlFor="fbl-provider" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Provider
            </label>
            <select
              id="fbl-provider"
              value={provider}
              onChange={(e) => setProvider(e.target.value)}
              className="mn-select text-sm"
            >
              <option value="google_postmaster">Google Postmaster</option>
              <option value="microsoft_snds">Microsoft SNDS</option>
              <option value="yahoo_cfl">Yahoo CFL</option>
            </select>
          </div>
          <div>
            <label htmlFor="fbl-domain" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Domain *
            </label>
            <input
              id="fbl-domain"
              type="text"
              required
              value={domain}
              onChange={(e) => setDomain(e.target.value)}
              placeholder="yourdomain.com"
              className="mn-input text-sm"
            />
          </div>
          <div>
            <label htmlFor="fbl-type" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Signal type
            </label>
            <select
              id="fbl-type"
              value={signalType}
              onChange={(e) => setSignalType(e.target.value)}
              className="mn-select text-sm"
            >
              <option value="spam_rate">Spam rate</option>
              <option value="complaint">Complaint (suppress)</option>
              <option value="reputation">Domain/IP reputation</option>
              <option value="trap_hits">Spam trap hits</option>
            </select>
          </div>
          <div>
            <label htmlFor="fbl-recipient" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Complaining recipient (optional)
            </label>
            <input
              id="fbl-recipient"
              type="email"
              value={recipient}
              onChange={(e) => setRecipient(e.target.value)}
              placeholder="user@example.com"
              className="mn-input text-sm"
            />
          </div>
          <div className="sm:col-span-2 lg:col-span-3">
            <label htmlFor="fbl-summary" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
              Summary / note
            </label>
            <input
              id="fbl-summary"
              type="text"
              value={summaryText}
              onChange={(e) => setSummaryText(e.target.value)}
              placeholder="e.g. SNDS status green, user spam rate 0.08%"
              className="mn-input text-sm"
            />
          </div>
          <div className="flex items-end">
            <button
              type="submit"
              disabled={submitting || !domain.trim()}
              className="min-h-[42px] w-full rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] hover:opacity-90 disabled:opacity-50"
            >
              {submitting ? "Recording…" : "Record FBL signal"}
            </button>
          </div>
        </form>

        {signals.length === 0 ? (
          <p className="mt-4 rounded-lg border border-dashed border-[var(--border-color)] p-4 text-sm text-[var(--text-secondary)]">
            No ARF or Postmaster/SNDS signals recorded yet.
          </p>
        ) : (
          <ul className="mt-4 space-y-2">
            {signals.map((sig) => (
              <li
                key={sig.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-xs"
              >
                <div className="min-w-0">
                  <p className="font-semibold text-[var(--text-primary)]">
                    {sig.provider} · {sig.domain} · {sig.signal_type}
                    {sig.recipient ? ` (${sig.recipient})` : ""}
                  </p>
                  {sig.summary && <p className="text-[var(--text-secondary)]">{sig.summary}</p>}
                </div>
                <span className="text-[var(--text-secondary)]">{formatDateTime(sig.created_at)}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
