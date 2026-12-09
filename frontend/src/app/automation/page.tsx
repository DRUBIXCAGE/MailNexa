"use client";

import { useCallback, useEffect, useState } from "react";
import { AutomationSubnav } from "@/components/AutomationSubnav";
import { StatusBadge } from "@/components/StatusBadge";
import { TruncatedText } from "@/components/TruncatedText";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { AutomationOverview } from "@/lib/types";

export default function AutomationPage() {
  const [data, setData] = useState<AutomationOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [sweeping, setSweeping] = useState(false);

  // Rate limit editor state
  const [rlScope, setRlScope] = useState<"domain" | "connection">("domain");
  const [rlKey, setRlKey] = useState("gmail.com");
  const [rlRate, setRlRate] = useState("20");
  const [rlBurst, setRlBurst] = useState("5");
  const [savingRl, setSavingRl] = useState(false);

  const loadData = useCallback(async () => {
    try {
      const res = await api.getAutomationOverview();
      setData(res);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load automation queue.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  useEffect(() => {
    if (!data || (data.in_flight_count === 0 && data.retrying_count === 0)) return;
    const id = setInterval(loadData, 3000);
    return () => clearInterval(id);
  }, [data, loadData]);

  const handleSweep = async () => {
    setSweeping(true);
    setNotice(null);
    try {
      const res = await api.runAutomationSweep();
      setNotice(
        `Sweep completed: dispatched ${res.dispatched} outbox event(s), re-queued ${res.requeued}, marked ${res.marked_unknown} uncertain.`
      );
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sweep failed.");
    } finally {
      setSweeping(false);
    }
  };

  const handleRetryDeadLetter = async (id: string) => {
    setBusyId(id);
    setNotice(null);
    try {
      await api.retryDeadLetter(id);
      setNotice("Dead-letter job re-queued via transactional outbox.");
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to retry dead-letter item.");
    } finally {
      setBusyId(null);
    }
  };

  const handleCancelDeadLetter = async (id: string) => {
    setBusyId(id);
    setNotice(null);
    try {
      await api.cancelDeadLetter(id);
      setNotice("Dead-letter job cancelled.");
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to cancel dead-letter item.");
    } finally {
      setBusyId(null);
    }
  };

  const handleResolveUnknown = async (jobId: string, decision: "MARK_ACCEPTED" | "RESEND") => {
    setBusyId(jobId);
    setNotice(null);
    try {
      await api.resolveUnknownJob(jobId, decision);
      setNotice(
        decision === "MARK_ACCEPTED"
          ? "Uncertain job manually confirmed as Accepted."
          : "Uncertain job manually scheduled for resend."
      );
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to resolve uncertain job.");
    } finally {
      setBusyId(null);
    }
  };

  const handleSaveRateLimit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (savingRl) return;
    setSavingRl(true);
    setError(null);
    setNotice(null);
    try {
      await api.saveRateLimit({
        scope: rlScope,
        key: rlKey.trim(),
        tokens_per_minute: Number(rlRate) || 20,
        burst: Number(rlBurst) || 5,
      });
      setNotice(`Saved rate limit for ${rlScope}:${rlKey.trim()}.`);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save rate limit.");
    } finally {
      setSavingRl(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-[var(--text-primary)]">
            Queue &amp; Automation
          </h1>
          <p className="mt-1 text-sm text-[var(--text-secondary)]">
            Monitor Celery worker jobs, exponential retries, domain rate limits, uncertain submissions, and dead letters.
          </p>
        </div>

        <button
          type="button"
          disabled={sweeping}
          onClick={handleSweep}
          className="min-h-[44px] self-start rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50 sm:self-auto"
        >
          {sweeping ? "Sweeping…" : "Run lease & outbox sweep"}
        </button>
      </div>

      <AutomationSubnav />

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

      <section className="grid grid-cols-2 gap-4 lg:grid-cols-5">
        <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-4">
          <p className="text-xs font-medium text-[var(--text-secondary)]">In Flight</p>
          <p className="mt-1 text-2xl font-bold text-[var(--text-primary)]">
            {data ? data.in_flight_count : "—"}
          </p>
        </div>
        <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-4">
          <p className="text-xs font-medium text-[var(--text-secondary)]">Retrying</p>
          <p className="mt-1 text-2xl font-bold text-[var(--warning)]">
            {data ? data.retrying_count : "—"}
          </p>
        </div>
        <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-4">
          <p className="text-xs font-medium text-[var(--text-secondary)]">Dead Letters</p>
          <p className="mt-1 text-2xl font-bold text-[var(--danger)]">
            {data ? data.open_dead_letter_count : "—"}
          </p>
        </div>
        <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-4">
          <p className="text-xs font-medium text-[var(--text-secondary)]">Uncertain (UNKNOWN)</p>
          <p className="mt-1 text-2xl font-bold text-[var(--danger)]">
            {data ? data.unknown_count : "—"}
          </p>
        </div>
        <div className="col-span-2 rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-4 lg:col-span-1">
          <p className="text-xs font-medium text-[var(--text-secondary)]">Pending Outbox</p>
          <p className="mt-1 text-2xl font-bold text-[var(--text-primary)]">
            {data ? data.undispatched_outbox_count : "—"}
          </p>
        </div>
      </section>

      {/* Uncertain Submissions (Manual decision required) */}
      {data && data.unknown_jobs.length > 0 && (
        <section className="rounded-xl border border-[var(--danger)] bg-[var(--danger-bg)] p-5">
          <h2 className="text-base font-semibold text-[var(--danger)]">
            Uncertain submissions requiring manual decision ({data.unknown_jobs.length})
          </h2>
          <p className="mt-1 text-xs text-[var(--text-primary)]">
            A worker lease expired after SMTP hand-off began. MailNexa never auto-resends UNKNOWN jobs to avoid duplicate invoices.
          </p>
          <ul className="mt-3 space-y-2.5">
            {data.unknown_jobs.map((job) => (
              <li
                key={job.id}
                className="flex flex-col gap-3 rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] p-3 text-sm sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="min-w-0">
                  <p className="font-semibold text-[var(--text-primary)]">
                    {job.order_number || "Email job"} · {job.recipient}
                  </p>
                  <p className="text-xs text-[var(--text-secondary)]">{job.error_detail}</p>
                </div>
                <div className="flex shrink-0 flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={busyId === job.id}
                    onClick={() => handleResolveUnknown(job.id, "MARK_ACCEPTED")}
                    className="min-h-[38px] rounded-lg border border-[var(--border-color)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
                  >
                    Confirm sent
                  </button>
                  <button
                    type="button"
                    disabled={busyId === job.id}
                    onClick={() => handleResolveUnknown(job.id, "RESEND")}
                    className="min-h-[38px] rounded-lg bg-[var(--accent)] px-3 py-1.5 text-xs font-semibold text-[var(--accent-text)]"
                  >
                    Manual resend
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* In-flight & Retrying */}
        <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
          <h2 className="text-base font-semibold text-[var(--text-primary)]">
            In-flight &amp; retrying jobs
          </h2>
          {loading ? (
            <p className="mt-3 text-sm text-[var(--text-secondary)]">Loading…</p>
          ) : !data || (data.in_flight_jobs.length === 0 && data.retrying_jobs.length === 0) ? (
            <p className="mt-3 rounded-lg border border-dashed border-[var(--border-color)] p-4 text-sm text-[var(--text-secondary)]">
              No active or retrying jobs right now.
            </p>
          ) : (
            <ul className="mt-3 space-y-2.5">
              {[...data.in_flight_jobs, ...data.retrying_jobs].map((job) => (
                <li
                  key={job.id}
                  className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-sm"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="min-w-0">
                      <p className="font-semibold text-[var(--text-primary)]">
                        {job.order_number || "Email job"}
                      </p>
                      <TruncatedText
                        text={job.recipient}
                        className="text-xs text-[var(--text-secondary)]"
                      />
                    </div>
                    <StatusBadge status={job.state} />
                  </div>
                  <p className="mt-1 text-xs text-[var(--text-secondary)]">
                    Attempts: {job.attempt_count}/{job.max_attempts}
                    {job.next_attempt_at ? ` · Next attempt: ${formatDateTime(job.next_attempt_at)}` : ""}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </section>

        {/* Dead-letter queue */}
        <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
          <h2 className="text-base font-semibold text-[var(--text-primary)]">
            Dead-letter queue
          </h2>
          {!data || data.dead_letters.length === 0 ? (
            <p className="mt-3 rounded-lg border border-dashed border-[var(--border-color)] p-4 text-sm text-[var(--text-secondary)]">
              No dead-letter jobs. Exhausted retries or permanent 5xx failures appear here.
            </p>
          ) : (
            <ul className="mt-3 space-y-2.5">
              {data.dead_letters.map((dl) => (
                <li
                  key={dl.id}
                  className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-sm"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="min-w-0">
                      <p className="font-semibold text-[var(--text-primary)]">
                        {dl.order_number || "Email job"} · {dl.recipient}
                      </p>
                      <p className="text-xs text-[var(--text-secondary)]">
                        Attempts: {dl.attempts} · {formatDateTime(dl.created_at)}
                      </p>
                    </div>
                    {dl.resolution ? (
                      <StatusBadge status={dl.resolution === "CANCELLED" ? "CANCELLED" : "QUEUED"} />
                    ) : (
                      <StatusBadge status="FAILED" />
                    )}
                  </div>
                  <TruncatedText text={dl.last_error} className="mt-1 text-xs text-[var(--danger)]" />
                  {!dl.resolution && (
                    <div className="mt-2.5 flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={busyId === dl.id}
                        onClick={() => handleRetryDeadLetter(dl.id)}
                        className="min-h-[36px] rounded bg-[var(--accent)] px-3 py-1 text-xs font-semibold text-[var(--accent-text)]"
                      >
                        Retry job
                      </button>
                      <button
                        type="button"
                        disabled={busyId === dl.id}
                        onClick={() => handleCancelDeadLetter(dl.id)}
                        className="min-h-[36px] rounded border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1 text-xs font-medium text-[var(--text-primary)]"
                      >
                        Cancel
                      </button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {/* Token-bucket rate limits */}
      <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
        <h2 className="text-base font-semibold text-[var(--text-primary)]">
          Domain &amp; connection pacing (token bucket)
        </h2>
        <p className="mt-1 text-xs text-[var(--text-secondary)]">
          Space out bursts per recipient domain (defaults: Gmail/Outlook 20/min, Yahoo 15/min, others 30/min, SMTP connection 60/min).
        </p>

        <form onSubmit={handleSaveRateLimit} className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <div>
            <label htmlFor="rl-scope" className="mb-1 block text-xs font-medium">
              Scope
            </label>
            <select
              id="rl-scope"
              value={rlScope}
              onChange={(e) => {
                const next = e.target.value as "domain" | "connection";
                setRlScope(next);
                if (next === "connection") setRlKey("smtp_default");
              }}
              className="mn-select text-sm"
            >
              <option value="domain">Recipient domain</option>
              <option value="connection">SMTP connection</option>
            </select>
          </div>
          <div>
            <label htmlFor="rl-key" className="mb-1 block text-xs font-medium">
              Key (domain or smtp_default)
            </label>
            <input
              id="rl-key"
              type="text"
              required
              value={rlKey}
              onChange={(e) => setRlKey(e.target.value)}
              className="mn-input text-sm"
            />
          </div>
          <div>
            <label htmlFor="rl-rate" className="mb-1 block text-xs font-medium">
              Emails / minute
            </label>
            <input
              id="rl-rate"
              type="text"
              inputMode="numeric"
              required
              value={rlRate}
              onChange={(e) => setRlRate(e.target.value)}
              className="mn-input text-sm"
            />
          </div>
          <div>
            <label htmlFor="rl-burst" className="mb-1 block text-xs font-medium">
              Burst capacity
            </label>
            <input
              id="rl-burst"
              type="text"
              inputMode="numeric"
              required
              value={rlBurst}
              onChange={(e) => setRlBurst(e.target.value)}
              className="mn-input text-sm"
            />
          </div>
          <div className="flex items-end">
            <button
              type="submit"
              disabled={savingRl}
              className="min-h-[48px] w-full rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)]"
            >
              {savingRl ? "Saving…" : "Save limit"}
            </button>
          </div>
        </form>

        {data && data.rate_limits.length > 0 && (
          <div className="mt-4 flex flex-wrap gap-2">
            {data.rate_limits.map((rl) => (
              <span
                key={rl.id}
                className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3 py-1.5 text-xs"
              >
                <strong>
                  {rl.scope}:{rl.key}
                </strong>{" "}
                — {rl.tokens_per_minute}/min (burst {rl.burst}, available {Number(rl.tokens).toFixed(1)})
              </span>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
