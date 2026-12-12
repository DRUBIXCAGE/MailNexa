/** Links for "buy credits" contacts saved by the superadmin. */

export function telegramLink(handle: string | null | undefined): string | null {
  const v = (handle ?? "").trim();
  if (!v) return null;
  if (/^https?:\/\//i.test(v)) return /^https:\/\/(t\.me|telegram\.me)\//i.test(v) ? v : null;
  const name = v.replace(/^@/, "").replace(/^(t\.me|telegram\.me)\//i, "");
  return /^[A-Za-z0-9_]{3,64}$/.test(name) ? `https://t.me/${name}` : null;
}

export function whatsappLink(number: string | null | undefined): string | null {
  const digits = (number ?? "").replace(/\D/g, "");
  return digits.length >= 7 ? `https://wa.me/${digits}` : null;
}
