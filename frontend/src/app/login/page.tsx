"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { authApi } from "@/lib/api";

function safeNext(raw: string | null): string {
  // Only same-site paths, never "//host" or full URLs.
  if (!raw || !raw.startsWith("/") || raw.startsWith("//") || raw.startsWith("/login")) return "/";
  return raw;
}

function LoginForm() {
  const params = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [setupRequired, setSetupRequired] = useState(false);

  useEffect(() => {
    authApi
      .status()
      .then((s) => setSetupRequired(s.setup_required))
      .catch(() => undefined);
  }, []);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const user = await authApi.login(email, password);
      window.location.assign(user.must_change_password ? "/account?required=1" : safeNext(params.get("next")));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed.");
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto mt-10 max-w-sm sm:mt-20">
      <div className="mb-6 flex items-center justify-center gap-2 text-xl font-bold text-[var(--text-primary)]">
        <span
          aria-hidden="true"
          className="inline-flex h-9 w-9 items-center justify-center rounded-md bg-[var(--accent)] text-sm font-bold text-[var(--accent-text)]"
        >
          MN
        </span>
        MailNexa
      </div>
      <form
        onSubmit={submit}
        className="space-y-4 rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-6"
      >
        <h1 className="text-lg font-semibold text-[var(--text-primary)]">Sign in</h1>
        {setupRequired && (
          <div role="status" className="rounded-lg border border-[var(--warning,#d97706)] p-3 text-sm text-[var(--text-primary)]">
            No superadmin account yet. On the server, set <code>SUPERADMIN_EMAIL</code> and{" "}
            <code>SUPERADMIN_PASSWORD</code> in <code>.env</code>, then restart the backend.
          </div>
        )}
        <div>
          <label htmlFor="login-email" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
            Email
          </label>
          <input
            id="login-email"
            type="email"
            autoComplete="username"
            required
            autoFocus
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="mn-input w-full"
          />
        </div>
        <div>
          <label htmlFor="login-password" className="mb-1 block text-xs font-medium text-[var(--text-secondary)]">
            Password
          </label>
          <input
            id="login-password"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="mn-input w-full"
          />
        </div>
        {error && (
          <div role="alert" className="rounded-lg border border-[var(--danger)] bg-[var(--danger-bg)] p-3 text-sm text-[var(--danger)]">
            {error}
          </div>
        )}
        <button
          type="submit"
          disabled={busy}
          className="min-h-[44px] w-full rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
        >
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <p className="text-xs text-[var(--text-secondary)]">Forgot your password? Ask your administrator to reset it.</p>
      </form>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={null}>
      <LoginForm />
    </Suspense>
  );
}
