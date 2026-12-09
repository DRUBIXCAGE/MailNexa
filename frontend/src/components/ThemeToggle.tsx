"use client";

import { useEffect, useState } from "react";

type ThemeChoice = "system" | "light" | "dark";

export function ThemeToggle() {
  const [choice, setChoice] = useState<ThemeChoice>("system");
  const [systemPref, setSystemPref] = useState<"light" | "dark">("light");

  useEffect(() => {
    try {
      const stored = localStorage.getItem("color-scheme");
      if (stored === "light" || stored === "dark") {
        setChoice(stored);
      } else {
        setChoice("system");
      }
    } catch {
      // ignore
    }

    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    setSystemPref(mq.matches ? "dark" : "light");
    const onChange = (e: MediaQueryListEvent) => setSystemPref(e.matches ? "dark" : "light");
    mq.addEventListener("change", onChange);

    const onStorage = (e: StorageEvent) => {
      if (e.key === "color-scheme") {
        const val = e.newValue === "light" || e.newValue === "dark" ? e.newValue : "system";
        setChoice(val);
        const meta = document.querySelector('meta[name="color-scheme"]');
        if (meta) meta.setAttribute("content", val === "system" ? "light dark" : val);
      }
    };
    window.addEventListener("storage", onStorage);

    return () => {
      mq.removeEventListener("change", onChange);
      window.removeEventListener("storage", onStorage);
    };
  }, []);

  const applyChoice = (next: ThemeChoice) => {
    setChoice(next);
    const meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) {
      meta.setAttribute("content", next === "system" ? "light dark" : next);
    }
    try {
      if (next === "system") {
        localStorage.removeItem("color-scheme");
      } else {
        localStorage.setItem("color-scheme", next);
      }
    } catch {
      // ignore
    }
  };

  return (
    <fieldset className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5">
      <legend className="px-1 text-base font-semibold text-[var(--text-primary)]">
        Appearance
      </legend>
      <p className="mt-1 text-sm text-[var(--text-secondary)]">
        Choose whether MailNexa follows your operating system theme or pins light/dark mode.
      </p>
      <div className="mt-3 flex flex-wrap gap-3">
        {(
          [
            { value: "system", label: `System (Currently ${systemPref})` },
            { value: "light", label: "Light" },
            { value: "dark", label: "Dark" },
          ] as const
        ).map((opt) => (
          <label
            key={opt.value}
            className="inline-flex min-h-[44px] cursor-pointer items-center gap-2 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3.5 py-2 text-sm font-medium text-[var(--text-primary)]"
          >
            <input
              type="radio"
              name="theme-choice"
              value={opt.value}
              checked={choice === opt.value}
              onChange={() => applyChoice(opt.value)}
            />
            <span>{opt.label}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
