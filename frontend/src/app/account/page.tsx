"use client";

import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useAuth } from "@/components/AuthProvider";
import { notifyToast } from "@/components/ToastViewport";
import { authApi } from "@/lib/api";
import { formatDateTime } from "@/lib/format";

const card = "space-y-4 rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5";
const label = "mb-1 block text-xs font-medium text-[var(--text-secondary)]";

function AccountInner() {
  const params = useSearchParams();
  const { user, setUser } = useAuth();
  const required = params.get("required") === "1" || Boolean(user?.must_change_password);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    if (next !== repeat) {
      setError("The new passwords don't match.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const updated = await authApi.changePassword(current, next);
      setUser(updated);
      setCurrent("");
      setNext("");
      setRepeat("");
      notifyToast("success", "Password changed. Other devices were signed out.");
      if (required) window.location.assign("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not change password.");
    } finally {
      setBusy(false);
    }
  };

  if (!user) return null;

  return (
    <div className="mx-auto max-w-xl space-y-6">
      <h1 className="text-2xl font-bold text-[var(--text-primary)]">My account</h1>

      {required && (
        <div role="alert" className="rounded-lg border border-[var(--danger)] bg-[var(--danger-bg)] p-3 text-sm text-[var(--danger)]">
          You signed in with a temporary password. Choose your own password to continue.
        </div>
      )}

      <section className={card} aria-label="Profile">
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
          <dt className="text-[var(--text-secondary)]">Name</dt>
          <dd className="text-[var(--text-primary)]">{user.name}</dd>
          <dt className="text-[var(--text-secondary)]">Email</dt>
          <dd className="text-[var(--text-primary)]">{user.email}</dd>
          <dt className="text-[var(--text-secondary)]">Role</dt>
          <dd className="text-[var(--text-primary)]">{user.role === "superadmin" ? "Superadmin" : "User"}</dd>
          <dt className="text-[var(--text-secondary)]">Last login</dt>
          <dd className="text-[var(--text-primary)]">{user.last_login_at ? formatDateTime(user.last_login_at) : "—"}</dd>
        </dl>
      </section>

      <form onSubmit={submit} className={card} aria-label="Change password">
        <h2 className="text-base font-semibold text-[var(--text-primary)]">Change password</h2>
        <div>
          <label htmlFor="pw-current" className={label}>Current password</label>
          <input id="pw-current" type="password" autoComplete="current-password" required value={current}
            onChange={(e) => setCurrent(e.target.value)} className="mn-input w-full" />
        </div>
        <div>
          <label htmlFor="pw-new" className={label}>New password (at least 10 characters)</label>
          <input id="pw-new" type="password" autoComplete="new-password" required minLength={10} value={next}
            onChange={(e) => setNext(e.target.value)} className="mn-input w-full" />
        </div>
        <div>
          <label htmlFor="pw-repeat" className={label}>Repeat new password</label>
          <input id="pw-repeat" type="password" autoComplete="new-password" required minLength={10} value={repeat}
            onChange={(e) => setRepeat(e.target.value)} className="mn-input w-full" />
        </div>
        {error && (
          <div role="alert" className="rounded-lg border border-[var(--danger)] bg-[var(--danger-bg)] p-3 text-sm text-[var(--danger)]">
            {error}
          </div>
        )}
        <button type="submit" disabled={busy}
          className="min-h-[44px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50">
          {busy ? "Saving…" : "Change password"}
        </button>
      </form>
    </div>
  );
}

export default function AccountPage() {
  return (
    <Suspense fallback={null}>
      <AccountInner />
    </Suspense>
  );
}
