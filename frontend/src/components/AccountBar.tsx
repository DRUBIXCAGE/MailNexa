"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { useAuth } from "@/components/AuthProvider";
import { ContactLinks } from "@/components/ContactLinks";
import { authApi, getViewAs, setViewAs } from "@/lib/api";
import type { AuthUser, CreditStatus } from "@/lib/types";

const LOW_CREDITS = 20;

/**
 * Strip under the menu:
 * - users see their credit balance, and "buy credits" contacts when it runs low;
 * - the superadmin can pick a user to see the app as that user ("view as").
 */
export function AccountBar() {
  const pathname = usePathname();
  const { user } = useAuth();
  const [credits, setCredits] = useState<CreditStatus | null>(null);
  const [viewAs, setViewAsState] = useState<{ id: string; label: string } | null>(null);
  const [users, setUsers] = useState<AuthUser[] | null>(null);

  useEffect(() => {
    setViewAsState(getViewAs());
  }, [pathname]);

  useEffect(() => {
    if (!user || user.must_change_password) return;
    if (user.role === "superadmin" && !viewAs) {
      setCredits(null);
      return;
    }
    let alive = true;
    const load = () =>
      authApi
        .myCredits()
        .then((c) => alive && setCredits(c))
        .catch(() => alive && setCredits(null));
    void load();
    const id = setInterval(load, 30000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, [user, viewAs, pathname]);

  useEffect(() => {
    if (user?.role !== "superadmin") return;
    authApi
      .listUsers()
      .then((list) => setUsers(list.filter((u) => u.role !== "superadmin")))
      .catch(() => setUsers(null));
  }, [user]);

  if (!user || pathname === "/login" || user.must_change_password) return null;

  const pickViewAs = (id: string) => {
    const target = users?.find((u) => u.id === id);
    setViewAs(target ? { id: target.id, label: target.name ? `${target.name} (${target.email})` : target.email } : null);
    // Reload so every page fetches that user's data from scratch.
    window.location.reload();
  };

  const low = credits && !credits.unlimited && credits.available <= LOW_CREDITS;
  const empty = credits && !credits.unlimited && credits.available <= 0;

  return (
    <div className="border-b border-[var(--border-color)] bg-[var(--bg-surface)]">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-2 text-sm sm:px-6">
        {user.role === "superadmin" ? (
          <label className="flex flex-wrap items-center gap-2 text-[var(--text-secondary)]">
            <span>Viewing data of</span>
            <select
              aria-label="View the app as"
              className="mn-select !w-auto !min-h-[36px] max-w-[20rem] !py-1 text-sm"
              value={viewAs?.id ?? ""}
              onChange={(e) => pickViewAs(e.target.value)}
            >
              <option value="">My own (superadmin)</option>
              {viewAs && !users?.some((u) => u.id === viewAs.id) && <option value={viewAs.id}>{viewAs.label}</option>}
              {(users ?? []).map((u) => (
                <option key={u.id} value={u.id}>
                  {u.name ? `${u.name} (${u.email})` : u.email}
                </option>
              ))}
            </select>
            {viewAs && (
              <span className="rounded-md bg-[var(--warning-bg)] px-2 py-0.5 text-xs font-semibold text-[var(--warning)]">
                Changes you make now are saved to this user&apos;s account
              </span>
            )}
          </label>
        ) : (
          <span className="text-[var(--text-secondary)]">Signed in as {user.name || user.email}</span>
        )}

        {credits && !credits.unlimited && (
          <div className="flex flex-wrap items-center gap-3">
            <Link
              href="/credits"
              className={`font-semibold no-underline ${empty ? "text-[var(--danger)]" : low ? "text-[var(--warning)]" : "text-[var(--text-primary)]"}`}
            >
              Credits: {credits.available.toLocaleString()}
              {credits.reserved > 0 && (
                <span className="font-normal text-[var(--text-secondary)]"> ({credits.reserved} waiting to send)</span>
              )}
            </Link>
            {low && user.role !== "superadmin" && <ContactLinks status={credits} />}
          </div>
        )}
      </div>
      {empty && (
        <div role="status" className="border-t border-[var(--danger)] bg-[var(--danger-bg)]">
          <p className="mx-auto max-w-6xl px-4 py-2 text-sm text-[var(--danger)] sm:px-6">
            {user.role === "superadmin"
              ? "This user has no credits available. Add credits on the Users page to let their emails go out."
              : credits.balance <= 0
                ? "You have no credits left. Emails wait in the queue and are sent once credits are added."
                : "All your credits are already used by emails waiting to send. New sends need more credits."}{" "}
            {user.role !== "superadmin" && credits.credits_note}
          </p>
        </div>
      )}
    </div>
  );
}
