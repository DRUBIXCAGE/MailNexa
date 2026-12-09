"use client";

import { useCallback, useEffect, useState } from "react";
import { AutomationSubnav } from "@/components/AutomationSubnav";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { ReconciliationReport } from "@/lib/types";

export default function ReconciliationPage() {
  const [reports, setReports] = useState<ReconciliationReport[]>([]);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadReports = useCallback(async () => {
    try {
      const data = await api.getReconciliationReports();
      setReports(data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load reconciliation reports.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadReports();
  }, [loadReports]);

  const handleRunNow = async () => {
    if (running) return;
    setRunning(true);
    setError(null);
    try {
      await api.runReconciliationNow();
      await loadReports();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to generate reconciliation report.");
    } finally {
      setRunning(false);
    }
  };

  const latest = reports[0] || null;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-[var(--text-primary)]">
            Reconciliation
          </h1>
          <p className="mt-1 text-sm text-[var(--text-secondary)]">
            Verify every order has an invoice and an explained send state, flagging stuck, unknown, or dead-letter jobs.
          </p>
        </div>

        <button
          type="button"
          disabled={running}
          onClick={handleRunNow}
          className="min-h-[44px] self-start rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50 sm:self-auto"
        >
          {running ? "Generating…" : "Run reconciliation now"}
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

      {!loading && !latest ? (
        <div className="rounded-xl border border-dashed border-[var(--border-color)] bg-[var(--bg-surface)] p-8 text-center">
          <p className="text-sm text-[var(--text-secondary)]">
            No reconciliation snapshots yet. Click <strong>Run reconciliation now</strong> to audit all orders.
          </p>
        </div>
      ) : latest ? (
        <div className="space-y-6">
          <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-semibold text-[var(--text-primary)]">
                Latest snapshot ({latest.report_date})
              </h2>
              <span className="text-xs text-[var(--text-secondary)]">
                Generated {formatDateTime(latest.created_at)}
              </span>
            </div>

            <dl className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
              {[
                { label: "Total Orders", value: latest.total_orders },
                { label: "Accepted", value: latest.accepted_count },
                { label: "In-flight (Sent)", value: latest.sent_count },
                { label: "Pending", value: latest.pending_count },
                { label: "Bounced", value: latest.bounced_count },
                { label: "Suppressed", value: latest.suppressed_count },
                { label: "Failed", value: latest.failed_count },
                { label: "Cancelled", value: latest.cancelled_count ?? 0 },
                { label: "Unknown", value: latest.unknown_count },
                { label: "Stuck", value: latest.stuck_count },
                { label: "Dead Letters", value: latest.dead_letter_count },
              ].map((stat) => (
                <div
                  key={stat.label}
                  className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3"
                >
                  <dt className="text-xs text-[var(--text-secondary)]">{stat.label}</dt>
                  <dd className="mt-1 text-xl font-bold text-[var(--text-primary)]">{stat.value}</dd>
                </div>
              ))}
            </dl>

            {latest.details_json?.flagged_orders && latest.details_json.flagged_orders.length > 0 ? (
              <div className="mt-5">
                <h3 className="text-sm font-semibold text-[var(--danger)]">
                  Flagged exceptions ({latest.details_json.flagged_orders.length})
                </h3>
                <ul className="mt-2 space-y-2">
                  {latest.details_json.flagged_orders.map((flag, i) => (
                    <li
                      key={i}
                      className="rounded-lg border border-[var(--danger)] bg-[var(--danger-bg)] p-3 text-xs"
                    >
                      <span className="font-semibold text-[var(--text-primary)]">
                        {flag.order_number} · {flag.issue}
                      </span>
                      <p className="mt-0.5 text-[var(--danger)]">{flag.detail}</p>
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              <p className="mt-4 rounded-lg border border-[var(--success)] bg-[var(--success-bg)] p-3 text-sm text-[var(--success)]">
                All {latest.total_orders} orders have invoice metadata and zero stuck, unknown, or dead-letter exceptions.
              </p>
            )}
          </section>
        </div>
      ) : null}
    </div>
  );
}
