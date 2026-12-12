"use client";

import { useCallback, useEffect, useState } from "react";
import { useAuth } from "@/components/AuthProvider";
import { notifyToast } from "@/components/ToastViewport";
import { api } from "@/lib/api";
import { browserTimeZone, formatDateTime } from "@/lib/format";
import type { QueueSettingsInput, QueueStatus } from "@/lib/types";

const TZ_OPTIONS = [
  "Asia/Kolkata",
  "UTC",
  "America/New_York",
  "America/Chicago",
  "America/Los_Angeles",
  "Europe/London",
  "Europe/Berlin",
  "Asia/Dubai",
  "Asia/Singapore",
  "Australia/Sydney",
];

const card = "space-y-4 rounded-xl border border-[var(--border-color)] bg-[var(--bg-surface)] p-5";
const label = "mb-1 block text-xs font-medium text-[var(--text-secondary)]";
const hint = "mt-1 text-xs text-[var(--text-secondary)]";

function Stat({ name, value }: { name: string; value: number }) {
  return (
    <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3">
      <div className="text-xs text-[var(--text-secondary)]">{name}</div>
      <div className="text-xl font-bold text-[var(--text-primary)]">{value}</div>
    </div>
  );
}

export default function QueueSettingsPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "superadmin";
  const [status, setStatus] = useState<QueueStatus | null>(null);
  const [form, setForm] = useState<QueueSettingsInput | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [toggling, setToggling] = useState(false);
  const [pauseReason, setPauseReason] = useState("");

  const applyStatus = useCallback((st: QueueStatus, resetForm: boolean) => {
    setStatus(st);
    if (resetForm) {
      const { paused: _p, paused_reason: _r, paused_at: _a, ...rest } = st.settings;
      setForm({ ...rest, apply_limits_to_all_accounts: false });
    }
  }, []);

  const load = useCallback(
    async (resetForm: boolean) => {
      try {
        applyStatus(await api.getQueueStatus(), resetForm);
        setError(null);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load queue settings.");
      }
    },
    [applyStatus]
  );

  useEffect(() => {
    load(true);
    const id = setInterval(() => load(false), 10000);
    return () => clearInterval(id);
  }, [load]);

  const set = <K extends keyof QueueSettingsInput>(key: K, value: QueueSettingsInput[K]) =>
    setForm((f) => (f ? { ...f, [key]: value } : f));

  const handleSave = async () => {
    if (!form || saving) return;
    setSaving(true);
    try {
      const st = await api.saveQueueSettings(form);
      applyStatus(st, true);
      notifyToast(
        "success",
        st.accounts_updated !== null
          ? `Queue settings saved and limits applied to ${st.accounts_updated} SMTP account(s).`
          : "Queue settings saved. They apply immediately, no restart needed."
      );
      setError(null);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Could not save queue settings.";
      setError(msg);
      notifyToast("error", msg);
    } finally {
      setSaving(false);
    }
  };

  const handleTogglePause = async () => {
    if (!status || toggling) return;
    setToggling(true);
    try {
      const st = status.settings.paused ? await api.resumeQueue() : await api.pauseQueue(pauseReason.trim());
      applyStatus(st, false);
      setPauseReason("");
      notifyToast(
        "success",
        st.settings.paused ? "Queue paused. Emails stay stored until you resume." : "Queue resumed."
      );
    } catch (err) {
      notifyToast("error", err instanceof Error ? err.message : "Could not change queue state.");
    } finally {
      setToggling(false);
    }
  };

  if (!status || !form) {
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-bold text-[var(--text-primary)]">Queue Settings</h1>
        {error ? (
          <div role="alert" className="rounded-xl border border-[var(--danger)] bg-[var(--danger-bg)] p-4 text-sm text-[var(--danger)]">
            {error}
          </div>
        ) : (
          <p className="text-sm text-[var(--text-secondary)]">Loading…</p>
        )}
      </div>
    );
  }

  const paused = status.settings.paused;
  const stateLabel = paused ? "Paused" : status.held ? "Outside sending hours" : "Sending";
  const stateColor = paused || status.held ? "var(--warning)" : "var(--success)";
  const tzChoices = Array.from(new Set([form.window_tz, browserTimeZone() || "UTC", ...TZ_OPTIONS]));

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-[var(--text-primary)]">Queue Settings</h1>
        <p className="mt-1 text-sm text-[var(--text-secondary)]">
          {isAdmin
            ? "Pause or resume sending, control speed and retries, and set sending hours for everyone. Changes apply immediately, no server restart needed."
            : "Your emails waiting to send, and the sending rules set by the admin."}
        </p>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-[var(--danger)] bg-[var(--danger-bg)] p-4 text-sm text-[var(--danger)]">
          {error}
        </div>
      )}

      {/* Status + pause / resume */}
      <section className={card} aria-label="Queue status">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <div className="text-xs font-medium uppercase tracking-wide text-[var(--text-secondary)]">Queue state</div>
            <div className="mt-1 flex items-center gap-2 text-lg font-bold" style={{ color: stateColor }}>
              <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: stateColor }} />
              {stateLabel}
            </div>
            {status.hold_reason && <p className={hint}>{status.hold_reason}</p>}
            {paused && status.settings.paused_at && (
              <p className={hint}>Paused since {formatDateTime(status.settings.paused_at)}</p>
            )}
          </div>
          {isAdmin && (
          <div className="flex flex-col gap-2 sm:w-80">
            {!paused && (
              <input
                type="text"
                value={pauseReason}
                onChange={(e) => setPauseReason(e.target.value)}
                placeholder="Reason (optional), e.g. fixing SMTP"
                className="mn-input text-sm"
                aria-label="Pause reason"
              />
            )}
            <button
              type="button"
              disabled={toggling}
              onClick={handleTogglePause}
              className={`min-h-[44px] rounded-lg px-4 py-2 text-sm font-semibold disabled:opacity-50 ${
                paused
                  ? "bg-[var(--accent)] text-[var(--accent-text)] hover:bg-[var(--accent-hover)]"
                  : "border border-[var(--warning)] bg-[var(--warning-bg)] text-[var(--warning)] hover:opacity-90"
              }`}
            >
              {toggling ? "Working…" : paused ? "Resume sending" : "Pause sending"}
            </button>
            <p className="text-xs text-[var(--text-secondary)]">
              {paused
                ? "Stored emails start going out within seconds of resuming."
                : "Pausing keeps every queued email stored. Use bulk resend meanwhile to change SMTP, format or subject."}
            </p>
          </div>
          )}
        </div>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat name="Queued" value={status.queued} />
          <Stat name="Scheduled for later" value={status.scheduled} />
          <Stat name="Waiting to retry" value={status.retrying} />
          <Stat name="Sending now" value={status.sending} />
        </div>
      </section>

      {!isAdmin && (
        <p className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 text-sm text-[var(--text-secondary)]">
          These sending rules are set by the admin and apply to everyone. Your own SMTP accounts&apos; limits can be
          changed under SMTP Settings.
        </p>
      )}

      <fieldset disabled={!isAdmin} className="contents">
      {/* Speed */}
      <section className={card} aria-label="Send speed">
        <h2 className="text-base font-semibold text-[var(--text-primary)]">Send speed</h2>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div>
            <label htmlFor="q-pace" className={label}>Gap between emails (seconds, per SMTP account)</label>
            <input
              id="q-pace"
              type="number"
              min={0}
              max={60}
              step={0.1}
              value={form.pace_ms / 1000}
              onChange={(e) => set("pace_ms", Math.round(Number(e.target.value || 0) * 1000))}
              className="mn-input text-sm"
            />
            <p className={hint}>0 = no gap. Higher is gentler on providers.</p>
          </div>
          <div>
            <label htmlFor="q-min" className={label}>Default emails per minute</label>
            <input
              id="q-min"
              type="number"
              min={1}
              max={10000}
              value={form.default_per_minute_limit}
              onChange={(e) => set("default_per_minute_limit", Number(e.target.value || 1))}
              className="mn-input text-sm"
            />
          </div>
          <div>
            <label htmlFor="q-day" className={label}>Default emails per day</label>
            <input
              id="q-day"
              type="number"
              min={1}
              max={1000000}
              value={form.default_daily_limit}
              onChange={(e) => set("default_daily_limit", Number(e.target.value || 1))}
              className="mn-input text-sm"
            />
          </div>
        </div>
        <label className="flex items-start gap-2 text-sm text-[var(--text-primary)]">
          <input
            type="checkbox"
            checked={form.apply_limits_to_all_accounts}
            onChange={(e) => set("apply_limits_to_all_accounts", e.target.checked)}
            className="mt-0.5 h-4 w-4 accent-[var(--accent)]"
          />
          <span>
            Also apply these per-minute / per-day limits to <strong>all existing SMTP accounts of every user</strong>
            <span className="block text-xs text-[var(--text-secondary)]">
              Otherwise they are used only for new accounts. Each account&apos;s own limit can still be edited in SMTP Settings.
            </span>
          </span>
        </label>
      </section>

      {/* Retries */}
      <section className={card} aria-label="Retries">
        <h2 className="text-base font-semibold text-[var(--text-primary)]">Retries</h2>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div>
            <label htmlFor="q-att" className={label}>Attempts per email (including the first)</label>
            <input
              id="q-att"
              type="number"
              min={1}
              max={10}
              value={form.max_attempts}
              onChange={(e) => set("max_attempts", Number(e.target.value || 1))}
              className="mn-input text-sm"
            />
            <p className={hint}>Applies to emails queued from now on.</p>
          </div>
          <div>
            <label htmlFor="q-rb" className={label}>First retry after (seconds)</label>
            <input
              id="q-rb"
              type="number"
              min={5}
              max={3600}
              value={form.retry_base_seconds}
              onChange={(e) => set("retry_base_seconds", Number(e.target.value || 5))}
              className="mn-input text-sm"
            />
            <p className={hint}>Doubles each time: {form.retry_base_seconds}s, {form.retry_base_seconds * 2}s, {form.retry_base_seconds * 4}s…</p>
          </div>
          <div>
            <label htmlFor="q-rm" className={label}>Longest wait between retries (seconds)</label>
            <input
              id="q-rm"
              type="number"
              min={5}
              max={86400}
              value={form.retry_max_seconds}
              onChange={(e) => set("retry_max_seconds", Number(e.target.value || 5))}
              className="mn-input text-sm"
            />
          </div>
        </div>
      </section>

      {/* Email typo auto-fix */}
      <section className={card} aria-label="Email typos">
        <div className="flex items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-[var(--text-primary)]">Email typos</h2>
          <label className="flex items-center gap-2 text-sm font-medium text-[var(--text-primary)]">
            <input
              type="checkbox"
              checked={form.auto_fix_emails}
              onChange={(e) => set("auto_fix_emails", e.target.checked)}
              className="h-4 w-4 accent-[var(--accent)]"
            />
            Fix obvious typos automatically
          </label>
        </div>
        <p className={hint}>
          Before sending, and on CSV import, corrects endings like <b>.con</b>, <b>.cmo</b>, <b>.comm</b>, <b>,com</b> to{" "}
          <b>.com</b>, and misspelled providers like <b>gmial.com</b> or <b>gmail.co</b> to <b>gmail.com</b>. Each fix is
          saved in the order&apos;s history. Unclear addresses are never guessed.
        </p>
      </section>

      {/* Sending hours */}
      <section className={card} aria-label="Sending hours">
        <div className="flex items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-[var(--text-primary)]">Sending hours</h2>
          <label className="flex items-center gap-2 text-sm font-medium text-[var(--text-primary)]">
            <input
              type="checkbox"
              checked={form.window_enabled}
              onChange={(e) => set("window_enabled", e.target.checked)}
              className="h-4 w-4 accent-[var(--accent)]"
            />
            Only send during these hours
          </label>
        </div>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div>
            <label htmlFor="q-ws" className={label}>From</label>
            <input
              id="q-ws"
              type="time"
              value={form.window_start}
              disabled={!form.window_enabled}
              onChange={(e) => set("window_start", e.target.value)}
              className="mn-input text-sm"
            />
          </div>
          <div>
            <label htmlFor="q-we" className={label}>Until</label>
            <input
              id="q-we"
              type="time"
              value={form.window_end}
              disabled={!form.window_enabled}
              onChange={(e) => set("window_end", e.target.value)}
              className="mn-input text-sm"
            />
          </div>
          <div>
            <label htmlFor="q-tz" className={label}>Timezone</label>
            <select
              id="q-tz"
              value={form.window_tz}
              disabled={!form.window_enabled}
              onChange={(e) => set("window_tz", e.target.value)}
              className="mn-select text-sm"
            >
              {tzChoices.map((tz) => (
                <option key={tz} value={tz}>
                  {tz}
                </option>
              ))}
            </select>
          </div>
        </div>
        <p className={hint}>
          Outside these hours emails wait in the queue and go out when the window opens. An overnight window such as
          22:00–06:00 works too.
        </p>
      </section>

      {isAdmin && <CreditContactsSection form={form} set={set} />}
      </fieldset>

      {isAdmin && (
      <div className="flex justify-end">
        <button
          type="button"
          disabled={saving}
          onClick={handleSave}
          className="min-h-[44px] rounded-lg bg-[var(--accent)] px-6 py-2 text-sm font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
        >
          {saving ? "Saving…" : "Save queue settings"}
        </button>
      </div>
      )}
    </div>
  );
}

function CreditContactsSection({
  form,
  set,
}: {
  form: QueueSettingsInput;
  set: <K extends keyof QueueSettingsInput>(key: K, value: QueueSettingsInput[K]) => void;
}) {
  return (
    <section className={card} aria-label="Buy credits contacts">
      <h2 className="text-base font-semibold text-[var(--text-primary)]">Buy credits contacts</h2>
      <p className={hint}>
        Shown to users when their credits run low, as &quot;Buy credits&quot; buttons. There is no online payment: users
        message you, pay, and you add credits on the Users page.
      </p>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor="q-tg" className={label}>Telegram username</label>
          <input
            id="q-tg"
            maxLength={100}
            placeholder="@yourname"
            value={form.contact_telegram ?? ""}
            onChange={(e) => set("contact_telegram", e.target.value)}
            className="mn-input text-sm"
          />
        </div>
        <div>
          <label htmlFor="q-wa" className={label}>WhatsApp number (with country code)</label>
          <input
            id="q-wa"
            maxLength={30}
            inputMode="tel"
            placeholder="+91 98765 43210"
            value={form.contact_whatsapp ?? ""}
            onChange={(e) => set("contact_whatsapp", e.target.value)}
            className="mn-input text-sm"
          />
        </div>
      </div>
      <div>
        <label htmlFor="q-cn" className={label}>Message to users (optional), e.g. prices</label>
        <textarea
          id="q-cn"
          maxLength={1000}
          rows={3}
          value={form.credits_note ?? ""}
          onChange={(e) => set("credits_note", e.target.value)}
          className="mn-input w-full text-sm"
        />
      </div>
    </section>
  );
}
