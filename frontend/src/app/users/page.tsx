"use client";

import { useCallback, useEffect, useState } from "react";
import { useAuth } from "@/components/AuthProvider";
import { LedgerTable } from "@/components/LedgerTable";
import { notifyToast } from "@/components/ToastViewport";
import { authApi } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { AuthUser, CreditLedgerEntry } from "@/lib/types";

const card = "space-y-4 rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5";
const label = "mb-1 block text-xs font-medium text-[var(--text-secondary)]";
const smallBtn =
  "rounded-md border border-[var(--border-color)] bg-[var(--bg-surface)] px-2 py-1 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] disabled:opacity-50";

function generatePassword(): string {
  const chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#%";
  const bytes = new Uint32Array(14);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => chars[b % chars.length]).join("");
}

export default function UsersPage() {
  const { user: me } = useAuth();
  const [users, setUsers] = useState<AuthUser[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [form, setForm] = useState({ email: "", name: "", password: "", must_change_password: true });
  const [creating, setCreating] = useState(false);
  const [formKey, setFormKey] = useState(0);
  const [shownPassword, setShownPassword] = useState<{ email: string; password: string } | null>(null);
  const [creditUser, setCreditUser] = useState<AuthUser | null>(null);

  const load = useCallback(async () => {
    try {
      setUsers(await authApi.listUsers());
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load users.");
    }
  }, []);

  useEffect(() => {
    if (me?.role === "superadmin") void load();
  }, [me, load]);

  if (!me) return null;
  if (me.role !== "superadmin") {
    return <p className="text-sm text-[var(--text-secondary)]">Only the superadmin can manage users.</p>;
  }

  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    if (creating) return;
    setCreating(true);
    setError(null);
    try {
      const created = await authApi.createUser(form);
      setShownPassword({ email: created.email, password: form.password });
      setForm({ email: "", name: "", password: "", must_change_password: true });
      setFormKey((k) => k + 1); // fresh form: no "invalid" styling on the emptied fields
      notifyToast("success", `User ${created.email} created.`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create user.");
    } finally {
      setCreating(false);
    }
  };

  const run = async (u: AuthUser, action: () => Promise<unknown>, done: string) => {
    setBusyId(u.id);
    setError(null);
    try {
      await action();
      notifyToast("success", done);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Action failed.");
    } finally {
      setBusyId(null);
    }
  };

  const resetPassword = (u: AuthUser) => {
    const pw = generatePassword();
    if (!window.confirm(`Reset the password for ${u.email}? They will be signed out and must choose a new password at next login.`)) return;
    void run(u, async () => {
      await authApi.resetPassword(u.id, pw, true);
      setShownPassword({ email: u.email, password: pw });
    }, `Password reset for ${u.email}.`);
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-[var(--text-primary)]">Users</h1>
        <p className="mt-1 text-sm text-[var(--text-secondary)]">
          People who can sign in to MailNexa. Each user has their own orders, customers, SMTP accounts, templates and
          billing profiles, and sends with prepaid credits (1 per email sent). You are the only superadmin.
        </p>
      </div>

      {shownPassword && (
        <div role="status" className="rounded-lg border border-[var(--success)] bg-[var(--bg-surface)] p-4 text-sm text-[var(--text-primary)]">
          <p>
            Temporary password for <b>{shownPassword.email}</b>:{" "}
            <code className="select-all rounded bg-[var(--bg-subtle)] px-2 py-1 text-base">{shownPassword.password}</code>
          </p>
          <p className="mt-1 text-xs text-[var(--text-secondary)]">
            Copy it now and share it privately. It won&apos;t be shown again.
          </p>
          <button type="button" className={`${smallBtn} mt-2`} onClick={() => setShownPassword(null)}>
            Done
          </button>
        </div>
      )}

      {error && (
        <div role="alert" className="rounded-lg border border-[var(--danger)] bg-[var(--danger-bg)] p-3 text-sm text-[var(--danger)]">
          {error}
        </div>
      )}

      <form key={formKey} onSubmit={create} className={card} aria-label="Add user">
        <h2 className="text-base font-semibold text-[var(--text-primary)]">Add user</h2>
        <div className="grid gap-4 sm:grid-cols-3">
          <div>
            <label htmlFor="u-email" className={label}>Email</label>
            <input id="u-email" type="email" required value={form.email} autoComplete="off"
              onChange={(e) => setForm((f) => ({ ...f, email: e.target.value }))} className="mn-input w-full" />
          </div>
          <div>
            <label htmlFor="u-name" className={label}>Name</label>
            <input id="u-name" value={form.name} autoComplete="off"
              onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} className="mn-input w-full" />
          </div>
          <div>
            <label htmlFor="u-pass" className={label}>Temporary password</label>
            <div className="flex gap-2">
              <input id="u-pass" type="text" required minLength={10} value={form.password} autoComplete="new-password"
                onChange={(e) => setForm((f) => ({ ...f, password: e.target.value }))} className="mn-input w-full" />
              <button type="button" className={smallBtn} onClick={() => setForm((f) => ({ ...f, password: generatePassword() }))}>
                Generate
              </button>
            </div>
          </div>
        </div>
        <label className="flex items-center gap-2 text-sm text-[var(--text-primary)]">
          <input type="checkbox" checked={form.must_change_password} className="h-4 w-4 accent-[var(--accent)]"
            onChange={(e) => setForm((f) => ({ ...f, must_change_password: e.target.checked }))} />
          Ask them to choose their own password at first login
        </label>
        <button type="submit" disabled={creating}
          className="min-h-[44px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50">
          {creating ? "Creating…" : "Create user"}
        </button>
      </form>

      {creditUser && (
        <CreditsPanel
          key={creditUser.id}
          user={users.find((x) => x.id === creditUser.id) ?? creditUser}
          onClose={() => setCreditUser(null)}
          onChanged={load}
        />
      )}

      <section className={card} aria-label="All users">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-[var(--text-secondary)]">
              <tr>
                <th className="py-2 pr-3">User</th>
                <th className="py-2 pr-3">Role</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3 text-right">Credits</th>
                <th className="py-2 pr-3">Last login</th>
                <th className="py-2">Actions</th>
              </tr>
            </thead>
            <tbody>
              {users.map((u) => {
                const isAdmin = u.role === "superadmin";
                const locked = u.locked_until && new Date(u.locked_until) > new Date();
                return (
                  <tr key={u.id} className="border-t border-[var(--border-color)]">
                    <td className="py-2 pr-3">
                      <div className="font-medium text-[var(--text-primary)]">{u.name}</div>
                      <div className="text-xs text-[var(--text-secondary)]">{u.email}</div>
                    </td>
                    <td className="py-2 pr-3">{isAdmin ? "Superadmin" : "User"}</td>
                    <td className="py-2 pr-3">
                      {!u.is_active ? (
                        <span className="text-[var(--danger)]">Disabled</span>
                      ) : locked ? (
                        <span className="text-[var(--danger)]">Locked (wrong passwords)</span>
                      ) : u.must_change_password ? (
                        <span className="text-[var(--text-secondary)]">Must set password</span>
                      ) : (
                        <span className="text-[var(--success)]">Active</span>
                      )}
                    </td>
                    <td className="py-2 pr-3 text-right font-medium">
                      {isAdmin ? "Unlimited" : u.credit_balance.toLocaleString()}
                    </td>
                    <td className="py-2 pr-3 text-xs">{u.last_login_at ? formatDateTime(u.last_login_at) : "Never"}</td>
                    <td className="py-2">
                      {isAdmin ? (
                        <span className="text-xs text-[var(--text-secondary)]">Change in My account</span>
                      ) : (
                        <div className="flex flex-wrap gap-2">
                          <button type="button" className={smallBtn} onClick={() => setCreditUser(u)}>
                            Credits
                          </button>
                          <button type="button" className={smallBtn} disabled={busyId === u.id}
                            onClick={() => void run(u, () => authApi.updateUser(u.id, { is_active: !u.is_active }),
                              u.is_active ? `${u.email} disabled and signed out.` : `${u.email} enabled.`)}>
                            {u.is_active ? "Disable" : locked ? "Enable & unlock" : "Enable"}
                          </button>
                          <button type="button" className={smallBtn} disabled={busyId === u.id} onClick={() => resetPassword(u)}>
                            Reset password
                          </button>
                          <button type="button" className={`${smallBtn} text-[var(--danger)]`} disabled={busyId === u.id}
                            onClick={() => {
                              if (window.confirm(`Delete ${u.email}? Only possible while they have no data; otherwise disable them.`)) {
                                void run(u, () => authApi.deleteUser(u.id), `${u.email} deleted.`);
                              }
                            }}>
                            Delete
                          </button>
                        </div>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function CreditsPanel({ user, onClose, onChanged }: { user: AuthUser; onClose: () => void; onChanged: () => Promise<void> }) {
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ledger, setLedger] = useState<CreditLedgerEntry[] | null>(null);

  const loadLedger = useCallback(() => {
    authApi.userLedger(user.id, 200).then(setLedger).catch(() => setLedger([]));
  }, [user.id]);

  useEffect(() => {
    loadLedger();
  }, [loadLedger]);

  const apply = async (sign: 1 | -1) => {
    const n = Number(amount);
    if (!Number.isInteger(n) || n <= 0) {
      setError("Enter a whole number of credits above 0.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const updated = await authApi.adjustCredits(user.id, sign * n, note);
      notifyToast("success", `${sign > 0 ? "Added" : "Removed"} ${n} credits. ${updated.email} now has ${updated.credit_balance}.`);
      setAmount("");
      setNote("");
      loadLedger();
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not change credits.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className={card} aria-label={`Credits for ${user.email}`}>
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-[var(--text-primary)]">Credits for {user.name || user.email}</h2>
          <p className="text-sm text-[var(--text-secondary)]">
            Balance: <b className="text-[var(--text-primary)]">{user.credit_balance.toLocaleString()}</b>. Adding credits
            also releases emails that were waiting for credits.
          </p>
        </div>
        <button type="button" className={smallBtn} onClick={onClose}>Close</button>
      </div>
      {error && (
        <div role="alert" className="rounded-lg border border-[var(--danger)] bg-[var(--danger-bg)] p-3 text-sm text-[var(--danger)]">
          {error}
        </div>
      )}
      <div className="grid gap-4 sm:grid-cols-[10rem_1fr_auto] sm:items-end">
        <div>
          <label htmlFor="c-amount" className={label}>Credits</label>
          <input id="c-amount" type="number" min={1} step={1} inputMode="numeric" value={amount}
            onChange={(e) => setAmount(e.target.value)} className="mn-input w-full" />
        </div>
        <div>
          <label htmlFor="c-note" className={label}>Note (e.g. payment reference)</label>
          <input id="c-note" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} className="mn-input w-full" />
        </div>
        <div className="flex gap-2">
          <button type="button" disabled={busy} onClick={() => void apply(1)}
            className="min-h-[40px] rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50">
            Add
          </button>
          <button type="button" disabled={busy} onClick={() => void apply(-1)}
            className="min-h-[40px] rounded-lg border border-[var(--border-color)] px-4 py-2 text-sm font-semibold text-[var(--danger)] hover:bg-[var(--bg-subtle)] disabled:opacity-50">
            Remove
          </button>
        </div>
      </div>
      <h3 className="pt-2 text-sm font-semibold text-[var(--text-primary)]">History</h3>
      {ledger === null ? <p className="text-sm text-[var(--text-secondary)]">Loading…</p> : <LedgerTable entries={ledger} />}
    </section>
  );
}
