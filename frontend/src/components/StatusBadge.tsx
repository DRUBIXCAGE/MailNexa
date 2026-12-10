interface StatusBadgeProps {
  status: string;
}

const STATUS_MAP: Record<string, { label: string; dotClass: string; textClass: string }> = {
  ACCEPTED: {
    label: "Accepted",
    dotClass: "bg-green-600 dark:bg-green-400",
    textClass: "text-[var(--success)] bg-[var(--success-bg)]",
  },
  SUCCESS: {
    label: "Connected",
    dotClass: "bg-green-600 dark:bg-green-400",
    textClass: "text-[var(--success)] bg-[var(--success-bg)]",
  },
  SENT: {
    label: "Accepted",
    dotClass: "bg-green-600 dark:bg-green-400",
    textClass: "text-[var(--success)] bg-[var(--success-bg)]",
  },
  REJECTED: {
    label: "Rejected",
    dotClass: "bg-red-600 dark:bg-red-400",
    textClass: "text-[var(--danger)] bg-[var(--danger-bg)]",
  },
  INVALID: {
    label: "Invalid Email",
    dotClass: "bg-red-600 dark:bg-red-400",
    textClass: "text-[var(--danger)] bg-[var(--danger-bg)]",
  },
  FAILED: {
    label: "Failed",
    dotClass: "bg-red-600 dark:bg-red-400",
    textClass: "text-[var(--danger)] bg-[var(--danger-bg)]",
  },
  SENDING: {
    label: "Sending",
    dotClass: "bg-amber-600 dark:bg-amber-400",
    textClass: "text-[var(--warning)] bg-[var(--warning-bg)]",
  },
  QUEUED: {
    label: "Queued",
    dotClass: "bg-amber-600 dark:bg-amber-400",
    textClass: "text-[var(--warning)] bg-[var(--warning-bg)]",
  },
  PENDING: {
    label: "Pending",
    dotClass: "bg-slate-500 dark:bg-slate-400",
    textClass: "text-[var(--text-secondary)] bg-[var(--bg-subtle)]",
  },
  CREATED: {
    label: "Ready",
    dotClass: "bg-slate-500 dark:bg-slate-400",
    textClass: "text-[var(--text-secondary)] bg-[var(--bg-subtle)]",
  },
  BOUNCED: {
    label: "Bounced",
    dotClass: "bg-red-600 dark:bg-red-400",
    textClass: "text-[var(--danger)] bg-[var(--danger-bg)]",
  },
  HARD: {
    label: "Hard Bounce",
    dotClass: "bg-red-600 dark:bg-red-400",
    textClass: "text-[var(--danger)] bg-[var(--danger-bg)]",
  },
  SOFT: {
    label: "Soft Bounce",
    dotClass: "bg-amber-600 dark:bg-amber-400",
    textClass: "text-[var(--warning)] bg-[var(--warning-bg)]",
  },
  PASS: {
    label: "Pass",
    dotClass: "bg-green-600 dark:bg-green-400",
    textClass: "text-[var(--success)] bg-[var(--success-bg)]",
  },
  FAIL: {
    label: "Fail",
    dotClass: "bg-red-600 dark:bg-red-400",
    textClass: "text-[var(--danger)] bg-[var(--danger-bg)]",
  },
  MISSING: {
    label: "Missing",
    dotClass: "bg-red-600 dark:bg-red-400",
    textClass: "text-[var(--danger)] bg-[var(--danger-bg)]",
  },
  ERROR: {
    label: "Error",
    dotClass: "bg-amber-600 dark:bg-amber-400",
    textClass: "text-[var(--warning)] bg-[var(--warning-bg)]",
  },
  INBOX: {
    label: "Inbox",
    dotClass: "bg-green-600 dark:bg-green-400",
    textClass: "text-[var(--success)] bg-[var(--success-bg)]",
  },
  SPAM: {
    label: "Spam",
    dotClass: "bg-red-600 dark:bg-red-400",
    textClass: "text-[var(--danger)] bg-[var(--danger-bg)]",
  },
  NOT_FOUND: {
    label: "Not found",
    dotClass: "bg-amber-600 dark:bg-amber-400",
    textClass: "text-[var(--warning)] bg-[var(--warning-bg)]",
  },
  NOT_LISTED: {
    label: "Not listed",
    dotClass: "bg-green-600 dark:bg-green-400",
    textClass: "text-[var(--success)] bg-[var(--success-bg)]",
  },
  LISTED: {
    label: "Listed",
    dotClass: "bg-red-600 dark:bg-red-400",
    textClass: "text-[var(--danger)] bg-[var(--danger-bg)]",
  },
  SKIPPED: {
    label: "Skipped",
    dotClass: "bg-slate-500 dark:bg-slate-400",
    textClass: "text-[var(--text-secondary)] bg-[var(--bg-subtle)]",
  },
  LOW: {
    label: "Low Risk (Estimate)",
    dotClass: "bg-green-600 dark:bg-green-400",
    textClass: "text-[var(--success)] bg-[var(--success-bg)]",
  },
  MODERATE: {
    label: "Moderate Risk (Estimate)",
    dotClass: "bg-amber-600 dark:bg-amber-400",
    textClass: "text-[var(--warning)] bg-[var(--warning-bg)]",
  },
  HIGH: {
    label: "High Risk (Estimate)",
    dotClass: "bg-red-600 dark:bg-red-400",
    textClass: "text-[var(--danger)] bg-[var(--danger-bg)]",
  },
  CRITICAL: {
    label: "Critical Risk (Estimate)",
    dotClass: "bg-red-600 dark:bg-red-400",
    textClass: "text-[var(--danger)] bg-[var(--danger-bg)]",
  },
  ALIGNED: {
    label: "Aligned",
    dotClass: "bg-green-600 dark:bg-green-400",
    textClass: "text-[var(--success)] bg-[var(--success-bg)]",
  },
  PARTIAL: {
    label: "Partial Alignment",
    dotClass: "bg-amber-600 dark:bg-amber-400",
    textClass: "text-[var(--warning)] bg-[var(--warning-bg)]",
  },
  UNALIGNED: {
    label: "Unaligned",
    dotClass: "bg-red-600 dark:bg-red-400",
    textClass: "text-[var(--danger)] bg-[var(--danger-bg)]",
  },
  UNKNOWN: {
    label: "Unverified",
    dotClass: "bg-slate-500 dark:bg-slate-400",
    textClass: "text-[var(--text-secondary)] bg-[var(--bg-subtle)]",
  },
  RETRYING: {
    label: "Retrying",
    dotClass: "bg-amber-600 dark:bg-amber-400",
    textClass: "text-[var(--warning)] bg-[var(--warning-bg)]",
  },
  SUPPRESSED: {
    label: "Suppressed",
    dotClass: "bg-slate-500 dark:bg-slate-400",
    textClass: "text-[var(--text-secondary)] bg-[var(--bg-subtle)]",
  },
  CANCELLED: {
    label: "Cancelled",
    dotClass: "bg-slate-500 dark:bg-slate-400",
    textClass: "text-[var(--text-secondary)] bg-[var(--bg-subtle)]",
  },
  ADDED: {
    label: "Added",
    dotClass: "bg-red-600 dark:bg-red-400",
    textClass: "text-[var(--danger)] bg-[var(--danger-bg)]",
  },
  REMOVED: {
    label: "Removed",
    dotClass: "bg-green-600 dark:bg-green-400",
    textClass: "text-[var(--success)] bg-[var(--success-bg)]",
  },
  ACTIVE: {
    label: "Active",
    dotClass: "bg-green-600 dark:bg-green-400",
    textClass: "text-[var(--success)] bg-[var(--success-bg)]",
  },
  COOLING: {
    label: "Cooling",
    dotClass: "bg-amber-600 dark:bg-amber-400",
    textClass: "text-[var(--warning)] bg-[var(--warning-bg)]",
  },
  PAUSED: {
    label: "Paused",
    dotClass: "bg-red-600 dark:bg-red-400",
    textClass: "text-[var(--danger)] bg-[var(--danger-bg)]",
  },
  UP: {
    label: "Up",
    dotClass: "bg-green-600 dark:bg-green-400",
    textClass: "text-[var(--success)] bg-[var(--success-bg)]",
  },
  DOWN: {
    label: "Down",
    dotClass: "bg-red-600 dark:bg-red-400",
    textClass: "text-[var(--danger)] bg-[var(--danger-bg)]",
  },
};

export function StatusBadge({ status }: StatusBadgeProps) {
  const key = (status || "PENDING").toUpperCase();
  const cfg = STATUS_MAP[key] || {
    label: status || "Unknown",
    dotClass: "bg-slate-500",
    textClass: "text-[var(--text-secondary)] bg-[var(--bg-subtle)]",
  };

  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border border-[var(--border-color)] px-2.5 py-0.5 text-xs font-semibold ${cfg.textClass}`}
    >
      <span aria-hidden="true" className={`h-2 w-2 shrink-0 rounded-full ${cfg.dotClass}`} />
      <span>{cfg.label}</span>
    </span>
  );
}
