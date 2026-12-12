"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useAuth } from "@/components/AuthProvider";

const SUB_LINKS = [
  { href: "/automation", label: "Queue & Dead-Letter", adminOnly: true },
  { href: "/suppressions", label: "Suppressions", adminOnly: true },
  { href: "/reconciliation", label: "Reconciliation", adminOnly: true },
  { href: "/templates", label: "Template Editor", adminOnly: false },
] as const;

export function AutomationSubnav() {
  const pathname = usePathname();
  const { user } = useAuth();
  const links = SUB_LINKS.filter((item) => !item.adminOnly || user?.role === "superadmin");
  return (
    <nav aria-label="Operations and templates" className="flex flex-wrap gap-2 border-b border-[var(--border-color)] pb-3">
      {links.map((item) => {
        const active = pathname.startsWith(item.href);
        return (
          <Link
            key={item.href}
            href={item.href}
            aria-current={active ? "page" : undefined}
            className={`inline-flex min-h-[40px] items-center rounded-lg border px-3.5 py-1.5 text-sm font-medium no-underline ${
              active
                ? "border-[var(--accent)] bg-[var(--bg-subtle)] font-semibold text-[var(--accent)]"
                : "border-[var(--border-color)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)]"
            }`}
          >
            {item.label}
          </Link>
        );
      })}
    </nav>
  );
}
