"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "@/components/AuthProvider";

const NAV_ITEMS = [
  { href: "/", label: "Dashboard" },
  { href: "/orders", label: "Orders" },
  { href: "/import", label: "Import" },
  { href: "/history", label: "Email History" },
  { href: "/queue", label: "Queue" },
  { href: "/deliverability", label: "Deliverability" },
  { href: "/settings", label: "SMTP Settings" },
] as const;

export function Navbar() {
  const pathname = usePathname();
  const { user, logout } = useAuth();
  const headerRef = useRef<HTMLElement>(null);
  const innerRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLUListElement>(null);
  const [isWide, setIsWide] = useState(true);

  const measureLayout = useCallback(() => {
    const header = headerRef.current;
    const inner = innerRef.current;
    const menu = menuRef.current;
    if (!header || !inner || !menu) return;

    const wasOpen = menu.matches(":popover-open");
    header.classList.add("is-measuring");
    header.classList.add("is-wide");
    menu.removeAttribute("popover");

    const fits = inner.scrollWidth <= inner.clientWidth + 1;
    setIsWide(fits);

    if (!fits) {
      header.classList.remove("is-wide");
      menu.setAttribute("popover", "auto");
      if (wasOpen) {
        try {
          menu.showPopover();
        } catch {
          // ignore if already open
        }
      }
    }

    requestAnimationFrame(() => {
      header.classList.remove("is-measuring");
    });
  }, []);

  useEffect(() => {
    measureLayout();
    const observer = new ResizeObserver(() => measureLayout());
    if (headerRef.current) observer.observe(headerRef.current);
    if (menuRef.current) observer.observe(menuRef.current);
    return () => observer.disconnect();
  }, [measureLayout]);

  const closePopoverOnNav = () => {
    if (!isWide && menuRef.current?.matches(":popover-open")) {
      try {
        menuRef.current.hidePopover();
      } catch {
        // ignore
      }
    }
  };

  if (pathname === "/login") return null;

  return (
    <header ref={headerRef} className={`site-header ${isWide ? "is-wide" : ""}`}>
      <div
        ref={innerRef}
        className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-4 py-3 sm:px-6"
      >
        <Link
          href="/"
          className="flex shrink-0 items-center gap-2 whitespace-nowrap text-lg font-bold tracking-tight text-[var(--text-primary)] no-underline"
        >
          <span
            aria-hidden="true"
            className="inline-flex h-8 w-8 items-center justify-center rounded-md bg-[var(--accent)] text-sm font-bold text-[var(--accent-text)]"
          >
            MN
          </span>
          <span>MailNexa</span>
        </Link>

        <nav className="shrink-0" aria-label="Primary">
          <button
            type="button"
            className="menu-button inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] px-3 py-2 text-sm font-medium text-[var(--text-primary)]"
            popoverTarget="site-menu"
            popoverTargetAction="toggle"
            aria-controls="site-menu"
          >
            <svg
              aria-hidden="true"
              width="18"
              height="18"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
            >
              <line x1="3" y1="6" x2="21" y2="6" />
              <line x1="3" y1="12" x2="21" y2="12" />
              <line x1="3" y1="18" x2="21" y2="18" />
            </svg>
            <span>Menu</span>
          </button>

          <ul id="site-menu" ref={menuRef} className="site-menu">
            {[
              ...NAV_ITEMS,
              ...(user?.role === "superadmin" ? [{ href: "/users", label: "Users" }] : []),
              ...(user && user.role !== "superadmin" ? [{ href: "/credits", label: "Credits" }] : []),
              ...(user ? [{ href: "/account", label: "My account" }] : []),
            ].map((item) => {
              const active =
                item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
              return (
                <li key={item.href}>
                  <Link
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    onClick={closePopoverOnNav}
                    className="nav-link block whitespace-nowrap rounded-md px-3 py-2 text-sm font-medium text-[var(--text-secondary)] no-underline hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)]"
                  >
                    {item.label}
                  </Link>
                </li>
              );
            })}
            {user && (
              <li>
                <button
                  type="button"
                  onClick={() => void logout()}
                  title={`Signed in as ${user.email}`}
                  className="nav-link block w-full whitespace-nowrap rounded-md px-3 py-2 text-left text-sm font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)]"
                >
                  Log out
                </button>
              </li>
            )}
          </ul>
        </nav>
      </div>
    </header>
  );
}
