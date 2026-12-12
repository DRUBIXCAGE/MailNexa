export function formatMoney(amount: string | number, currency = "USD"): string {
  const num = typeof amount === "number" ? amount : Number(amount);
  if (Number.isNaN(num)) {
    return `${currency} ${amount}`;
  }
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(num);
  } catch {
    return `${currency} ${num.toFixed(2)}`;
  }
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatQty(qty: string | number): string {
  const text = String(qty);
  if (!text.includes(".")) return text;
  return text.replace(/\.?0+$/, "");
}

/** The browser's local calendar date as YYYY-MM-DD (not UTC), for "today" filters. */
export function localToday(): string {
  const d = new Date();
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${mm}-${dd}`;
}

/** The browser's IANA timezone (e.g. "Asia/Kolkata") so the backend uses the same local day. */
export function browserTimeZone(): string | undefined {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || undefined;
  } catch {
    return undefined;
  }
}
