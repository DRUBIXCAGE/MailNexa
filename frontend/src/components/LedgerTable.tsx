import { formatDateTime } from "@/lib/format";
import type { CreditLedgerEntry } from "@/lib/types";

const KIND_LABEL: Record<CreditLedgerEntry["kind"], string> = {
  topup: "Added by admin",
  deduct: "Removed by admin",
  send: "Email sent",
};

export function LedgerTable({ entries }: { entries: CreditLedgerEntry[] }) {
  if (entries.length === 0) return <p className="text-sm text-[var(--text-secondary)]">No credit activity yet.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="text-xs text-[var(--text-secondary)]">
          <tr>
            <th className="py-2 pr-3">When</th>
            <th className="py-2 pr-3">What</th>
            <th className="py-2 pr-3 text-right">Change</th>
            <th className="py-2 pr-3 text-right">Balance after</th>
            <th className="py-2">Note</th>
          </tr>
        </thead>
        <tbody>
          {entries.map((e) => (
            <tr key={e.id} className="border-t border-[var(--border-color)]">
              <td className="py-2 pr-3 text-xs">{formatDateTime(e.created_at)}</td>
              <td className="py-2 pr-3">{KIND_LABEL[e.kind]}</td>
              <td className={`py-2 pr-3 text-right font-medium ${e.delta < 0 ? "text-[var(--danger)]" : "text-[var(--success)]"}`}>
                {e.delta > 0 ? `+${e.delta}` : e.delta}
              </td>
              <td className="py-2 pr-3 text-right">{e.balance_after}</td>
              <td className="py-2 text-xs text-[var(--text-secondary)]">{e.note ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
