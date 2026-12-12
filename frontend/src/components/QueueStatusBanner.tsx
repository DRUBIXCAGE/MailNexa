"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useAuth } from "@/components/AuthProvider";
import { notifyToast } from "@/components/ToastViewport";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { QueueStatus } from "@/lib/types";

/** Shows a warning bar whenever the queue is paused or outside sending hours. */
export function QueueStatusBanner({ refreshKey = 0 }: { refreshKey?: number }) {
  const { user } = useAuth();
  const isAdmin = user?.role === "superadmin";
  const [status, setStatus] = useState<QueueStatus | null>(null);
  const [resuming, setResuming] = useState(false);

  const load = useCallback(() => {
    api.getQueueStatus().then(setStatus).catch(() => setStatus(null));
  }, []);

  useEffect(() => {
    load();
    const id = setInterval(load, 15000);
    return () => clearInterval(id);
  }, [load, refreshKey]);

  if (!status || !status.held) return null;

  const paused = status.settings.paused;
  const handleResume = async () => {
    setResuming(true);
    try {
      setStatus(await api.resumeQueue());
      notifyToast("success", "Queue resumed. Stored emails will start sending within a few seconds.");
    } catch (err) {
      notifyToast("error", err instanceof Error ? err.message : "Could not resume the queue.");
    } finally {
      setResuming(false);
    }
  };

  return (
    <div
      role="status"
      className="flex flex-col gap-3 rounded-xl border border-[var(--warning)] bg-[var(--warning-bg)] p-4 text-sm text-[var(--warning)] sm:flex-row sm:items-center sm:justify-between"
    >
      <div className="space-y-1">
        <p className="font-semibold">
          {paused ? "Sending is paused" : "Outside sending hours"}: {status.queued} email
          {status.queued === 1 ? "" : "s"} stored in the queue
          {status.retrying ? `, ${status.retrying} waiting to retry` : ""}.
        </p>
        <p className="text-xs opacity-90">
          {paused
            ? `${isAdmin ? "Nothing is sent until you resume." : "The admin paused sending for everyone; your emails go out when it resumes."}${status.settings.paused_reason ? ` Reason: ${status.settings.paused_reason}.` : ""} You can still edit and bulk-resend queued emails meanwhile.`
            : `Sending resumes automatically at ${formatDateTime(status.next_window_open)} (${status.settings.window_start}–${status.settings.window_end} ${status.settings.window_tz}).`}
        </p>
      </div>
      <div className="flex shrink-0 gap-2">
        <Link
          href="/queue"
          className="inline-flex min-h-[40px] items-center rounded-lg border border-[var(--warning)] px-4 py-2 text-xs font-semibold text-[var(--warning)] no-underline hover:opacity-90"
        >
          Queue settings
        </Link>
        {paused && isAdmin && (
          <button
            type="button"
            disabled={resuming}
            onClick={handleResume}
            className="min-h-[40px] rounded-lg bg-[var(--accent)] px-4 py-2 text-xs font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
          >
            {resuming ? "Resuming…" : "Resume sending"}
          </button>
        )}
      </div>
    </div>
  );
}
