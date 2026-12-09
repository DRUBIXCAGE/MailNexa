"use client";

import { useCallback, useEffect, useState } from "react";
import { AutomationSubnav } from "@/components/AutomationSubnav";
import { StatusBadge } from "@/components/StatusBadge";
import { TruncatedText } from "@/components/TruncatedText";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { SuppressionPageData } from "@/lib/types";

export default function SuppressionsPage() {
  const [data, setData] = useState<SuppressionPageData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [address, setAddress] = useState("");
  const [reason, setReason] = useState<"manual" | "complaint" | "bounce">("manual");
  const [detail, setDetail] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const loadData = useCallback(async () => {
    try {
      const res = await api.getSuppressions();
      setData(res);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load suppression list.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!address.trim() || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      await api.addSuppression({
        address: address.trim(),
        reason,
        detail: detail.trim() || undefined,
      });
      setAddress("");
      setDetail("");
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not add address to suppression list.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleRemove = async (id: string) => {
    setError(null);
    try {
      await api.removeSuppression(id);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove suppression.");
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-[var(--text-primary)]">
          Suppressions
        </h1>
        <p className="mt-1 text-sm text-[var(--text-secondary)]">
          Hard bounces and complaints are suppressed automatically so future sends are skipped with an audit trail.
        </p>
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

      <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
        <h2 className="text-base font-semibold text-[var(--text-primary)]">Add address manually</h2>
        <form onSubmit={handleAdd} className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label htmlFor="sup-email" className="mb-1 block text-xs font-medium">
              Email address *
            </label>
            <input
              id="sup-email"
              type="email"
              required
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              className="mn-input text-sm"
            />
          </div>
          <div>
            <label htmlFor="sup-reason" className="mb-1 block text-xs font-medium">
              Reason
            </label>
            <select
              id="sup-reason"
              value={reason}
              onChange={(e) => setReason(e.target.value as "manual" | "complaint" | "bounce")}
              className="mn-select text-sm"
            >
              <option value="manual">Manual</option>
              <option value="complaint">Complaint</option>
              <option value="bounce">Bounce</option>
            </select>
          </div>
          <div>
            <label htmlFor="sup-detail" className="mb-1 block text-xs font-medium">
              Note (optional)
            </label>
            <input
              id="sup-detail"
              type="text"
              value={detail}
              onChange={(e) => setDetail(e.target.value)}
              className="mn-input text-sm"
            />
          </div>
          <div className="flex items-end">
            <button
              type="submit"
              disabled={submitting}
              className="min-h-[48px] w-full rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)]"
            >
              {submitting ? "Adding…" : "Suppress address"}
            </button>
          </div>
        </form>
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
          <h2 className="text-base font-semibold text-[var(--text-primary)]">
            Active suppressions ({data ? data.entries.length : 0})
          </h2>
          {loading ? (
            <p className="mt-3 text-sm text-[var(--text-secondary)]">Loading…</p>
          ) : !data || data.entries.length === 0 ? (
            <p className="mt-3 rounded-lg border border-dashed border-[var(--border-color)] p-4 text-sm text-[var(--text-secondary)]">
              No suppressed addresses yet.
            </p>
          ) : (
            <ul className="mt-3 space-y-2.5">
              {data.entries.map((item) => (
                <li
                  key={item.id}
                  className="flex flex-col gap-2 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-sm sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="min-w-0">
                    <TruncatedText
                      text={item.address}
                      className="font-semibold text-[var(--text-primary)]"
                    />
                    <p className="text-xs text-[var(--text-secondary)]">
                      Reason: {item.reason} · By {item.created_by} · {formatDateTime(item.created_at)}
                    </p>
                    {item.detail && (
                      <TruncatedText
                        text={item.detail}
                        className="mt-0.5 text-xs text-[var(--text-secondary)]"
                      />
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => handleRemove(item.id)}
                    className="min-h-[36px] shrink-0 rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1 text-xs font-medium text-[var(--danger)] hover:bg-[var(--danger-bg)]"
                  >
                    Remove (Override)
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
          <h2 className="text-base font-semibold text-[var(--text-primary)]">Audit log</h2>
          {!data || data.audit_logs.length === 0 ? (
            <p className="mt-3 rounded-lg border border-dashed border-[var(--border-color)] p-4 text-sm text-[var(--text-secondary)]">
              No suppression changes logged yet.
            </p>
          ) : (
            <ul className="mt-3 space-y-2">
              {data.audit_logs.map((log) => (
                <li
                  key={log.id}
                  className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <TruncatedText
                      text={log.address}
                      className="font-semibold text-[var(--text-primary)]"
                    />
                    <StatusBadge status={log.action} />
                  </div>
                  <p className="mt-1 text-[var(--text-secondary)]">
                    Reason: {log.reason} · Actor: {log.actor} · {formatDateTime(log.created_at)}
                  </p>
                  {log.detail && (
                    <p className="mt-0.5 text-[var(--text-secondary)]">{log.detail}</p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}
