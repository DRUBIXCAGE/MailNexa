"use client";

import { useEffect, useState } from "react";
import { ContactLinks } from "@/components/ContactLinks";
import { LedgerTable } from "@/components/LedgerTable";
import { authApi } from "@/lib/api";
import type { CreditLedgerEntry, CreditStatus } from "@/lib/types";

const card = "rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5";

export default function CreditsPage() {
  const [status, setStatus] = useState<CreditStatus | null>(null);
  const [ledger, setLedger] = useState<CreditLedgerEntry[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([authApi.myCredits(), authApi.myLedger(200)])
      .then(([s, l]) => {
        setStatus(s);
        setLedger(l);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load credits."));
  }, []);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-[var(--text-primary)]">Credits</h1>
        <p className="mt-1 text-sm text-[var(--text-secondary)]">
          Each email that is delivered to the mail server uses 1 credit. Failed emails are free. Credits are prepaid and
          added by the admin.
        </p>
      </div>

      {error && (
        <div role="alert" className="rounded-lg border border-[var(--danger)] bg-[var(--danger-bg)] p-3 text-sm text-[var(--danger)]">
          {error}
        </div>
      )}

      {status && status.unlimited && (
        <div className={card}>
          <p className="text-sm text-[var(--text-primary)]">You are the superadmin: your sending is unlimited.</p>
        </div>
      )}

      {status && !status.unlimited && (
        <>
          <div className="grid gap-4 sm:grid-cols-3">
            <div className={card}>
              <p className="text-xs text-[var(--text-secondary)]">Available to send</p>
              <p className={`text-3xl font-bold ${status.available <= 0 ? "text-[var(--danger)]" : "text-[var(--text-primary)]"}`}>
                {status.available.toLocaleString()}
              </p>
            </div>
            <div className={card}>
              <p className="text-xs text-[var(--text-secondary)]">Balance</p>
              <p className="text-3xl font-bold text-[var(--text-primary)]">{status.balance.toLocaleString()}</p>
            </div>
            <div className={card}>
              <p className="text-xs text-[var(--text-secondary)]">Waiting to send (will use credits)</p>
              <p className="text-3xl font-bold text-[var(--text-primary)]">{status.reserved.toLocaleString()}</p>
            </div>
          </div>
          <div className={`${card} space-y-3`}>
            <h2 className="text-base font-semibold text-[var(--text-primary)]">Buy credits</h2>
            <p className="text-sm text-[var(--text-secondary)]">
              Credits can&apos;t be bought online. Message the admin, pay as agreed, and they will add the credits to your
              account.
            </p>
            {status.credits_note && <p className="whitespace-pre-line text-sm text-[var(--text-primary)]">{status.credits_note}</p>}
            <ContactLinks status={status} />
          </div>
        </>
      )}

      {status && !status.unlimited && (
        <section className={card} aria-label="Credit history">
          <h2 className="mb-3 text-base font-semibold text-[var(--text-primary)]">History</h2>
          <LedgerTable entries={ledger} />
        </section>
      )}
    </div>
  );
}
