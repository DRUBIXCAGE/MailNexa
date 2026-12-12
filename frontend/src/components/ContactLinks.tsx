import { telegramLink, whatsappLink } from "@/lib/contact";
import type { CreditStatus } from "@/lib/types";

const linkCls =
  "inline-flex min-h-[36px] items-center rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-1.5 text-xs font-semibold text-[var(--text-primary)] no-underline hover:bg-[var(--bg-subtle)]";

/** "Buy credits" buttons: Telegram / WhatsApp chats with the admin. */
export function ContactLinks({ status }: { status: Pick<CreditStatus, "contact_telegram" | "contact_whatsapp"> }) {
  const tg = telegramLink(status.contact_telegram);
  const wa = whatsappLink(status.contact_whatsapp);
  if (!tg && !wa) {
    return <span className="text-xs">Contact the admin to buy credits.</span>;
  }
  return (
    <span className="inline-flex flex-wrap gap-2">
      {tg && (
        <a href={tg} target="_blank" rel="noopener noreferrer" className={linkCls}>
          Buy credits on Telegram
        </a>
      )}
      {wa && (
        <a href={wa} target="_blank" rel="noopener noreferrer" className={linkCls}>
          Buy credits on WhatsApp
        </a>
      )}
    </span>
  );
}
