import { browserTimeZone } from "./format";
import type {
  AuthUser,
  CreditLedgerEntry,
  CreditStatus,
  UserCreateInput,
  BulkResendRequest,
  BulkResendResult,
  QueueSettingsInput,
  QueueStatus,
  AccountAuditLog,
  AuthGateCheck,
  AutomationOverview,
  BillingProfile,
  BillingProfilePayload,
  BounceMailbox,
  BouncePollResult,
  BulkCancelResult,
  BusinessProfile,
  CreateInvoiceVersionPayload,
  DashboardSummary,
  DeliverabilitySignal,
  DeliverabilitySummary,
  DispatchQueuedResult,
  EmailBodySettings,
  EmailJob,
  HookIngestResult,
  ImapSecurityMode,
  ImapTestResult,
  ImportCommitResponse,
  ImportUploadResponse,
  ImportValidateResponse,
  InvoiceOutputFormat,
  InvoicePreview,
  InvoiceTemplate,
  ItemsRegionConfig,
  OrderAmountsUpdatePayload,
  OrderContactUpdatePayload,
  OrderDetail,
  OrderListItem,
  ProviderPreset,
  RateLimitItem,
  ReconciliationReport,
  RendererHealth,
  SecurityMode,
  SeedMailbox,
  SeedProvider,
  SendBatchResponse,
  SmtpAccount,
  SmtpAccountCsvImportResult,
  SmtpAccountPayload,
  SmtpSettings,
  SmtpTestResult,
  SuppressionEntry,
  SuppressionPageData,
  SystemHealthResponse,
  TemplateFieldMapping,
  TemplateFont,
  TemplatesPageData,
  TemplateVersion,
} from "./types";

const BACKEND_UNREACHABLE_MSG = "Couldn't reach the server — is the backend running?";

async function parseFailedResponse(res: Response): Promise<string> {
  const ctype = res.headers.get("content-type") || "";
  if (ctype.includes("application/json")) {
    try {
      const body = await res.json();
      if (typeof body?.detail === "string" && body.detail.trim()) {
        return body.detail;
      }
      if (Array.isArray(body?.detail) && body.detail[0]?.msg) {
        return body.detail[0].msg;
      }
    } catch {
      // fall through
    }
  } else {
    try {
      const text = await res.text();
      if (
        res.status >= 502 ||
        (res.status === 500 &&
          (!text.trim() ||
            /ECONNREFUSED|Internal Server Error|connect ECONNREFUSED|proxy/i.test(text)))
      ) {
        return BACKEND_UNREACHABLE_MSG;
      }
    } catch {
      // fall through
    }
  }
  if (res.status >= 502) {
    return BACKEND_UNREACHABLE_MSG;
  }
  return `Request failed (${res.status})`;
}

/** Superadmin only: the user whose data the app shows ("view as"). Kept per browser tab. */
export const VIEW_AS_KEY = "mailnexa.viewAs";
export const VIEW_AS_HEADER = "X-MailNexa-View-As";
const VIEW_AS_GONE = "The user you are viewing no longer exists.";

export function getViewAs(): { id: string; label: string } | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.sessionStorage.getItem(VIEW_AS_KEY);
    return raw ? (JSON.parse(raw) as { id: string; label: string }) : null;
  } catch {
    return null;
  }
}

export function setViewAs(target: { id: string; label: string } | null): void {
  if (target) window.sessionStorage.setItem(VIEW_AS_KEY, JSON.stringify(target));
  else window.sessionStorage.removeItem(VIEW_AS_KEY);
}

function withViewAs(path: string, init?: RequestInit): RequestInit | undefined {
  const target = getViewAs();
  if (!target || path.startsWith("/api/auth/") || path.startsWith("/api/users")) return init;
  const headers = new Headers(init?.headers);
  headers.set(VIEW_AS_HEADER, target.id);
  return { ...init, headers };
}

async function rawFetch(path: string, init?: RequestInit): Promise<Response> {
  let res: Response;
  try {
    res = await fetch(path, {
      ...withViewAs(path, init),
      cache: "no-store",
    });
  } catch {
    throw new Error(BACKEND_UNREACHABLE_MSG);
  }
  if (!res.ok) {
    const message = await parseFailedResponse(res);
    if (res.status === 400 && message === VIEW_AS_GONE && typeof window !== "undefined") {
      setViewAs(null);
      window.location.reload();
    }
    handleAuthFailure(path, res.status, message);
    throw new Error(message);
  }
  return res;
}

export const PASSWORD_CHANGE_REQUIRED = "password_change_required";

/** Send the browser to the login page (or the password page) when the session is missing. */
function handleAuthFailure(path: string, status: number, message: string): void {
  if (typeof window === "undefined" || path.startsWith("/api/auth/")) return;
  const here = window.location.pathname + window.location.search;
  if (status === 401 && window.location.pathname !== "/login") {
    window.location.assign(`/login?next=${encodeURIComponent(here)}`);
  } else if (status === 403 && message === PASSWORD_CHANGE_REQUIRED && window.location.pathname !== "/account") {
    window.location.assign("/account?required=1");
  }
}

export const PAGE_SIZE = 100;

export interface Page<T> {
  items: T[];
  total: number;
}

export interface ListPaging {
  limit?: number;
  offset?: number;
}

async function requestPage<T>(path: string): Promise<Page<T>> {
  const res = await rawFetch(path);
  const items = (await res.json()) as T[];
  const header = res.headers.get("X-Total-Count");
  const total = header !== null && !Number.isNaN(Number(header)) ? Number(header) : items.length;
  return { items, total };
}

function applyListParams(
  params: URLSearchParams,
  filters?: { date_from?: string; date_to?: string } & ListPaging
): void {
  if (filters?.date_from || filters?.date_to) {
    const tz = browserTimeZone();
    if (tz) params.set("tz", tz);
  }
  if (filters?.limit !== undefined) params.set("limit", String(filters.limit));
  if (filters?.offset) params.set("offset", String(filters.offset));
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await rawFetch(path, init);
  if (res.status === 204) {
    return undefined as T;
  }
  return res.json() as Promise<T>;
}

const jsonInit = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
});

export const authApi = {
  status(): Promise<{ setup_required: boolean }> {
    return request("/api/auth/status");
  },
  login(email: string, password: string): Promise<AuthUser> {
    return request<AuthUser>("/api/auth/login", jsonInit("POST", { email, password }));
  },
  logout(): Promise<void> {
    return request<void>("/api/auth/logout", { method: "POST" });
  },
  me(): Promise<AuthUser> {
    return request<AuthUser>("/api/auth/me");
  },
  changePassword(current_password: string, new_password: string): Promise<AuthUser> {
    return request<AuthUser>("/api/auth/change-password", jsonInit("POST", { current_password, new_password }));
  },
  listUsers(): Promise<AuthUser[]> {
    return request<AuthUser[]>("/api/users");
  },
  createUser(input: UserCreateInput): Promise<AuthUser> {
    return request<AuthUser>("/api/users", jsonInit("POST", input));
  },
  updateUser(id: string, patch: { name?: string; is_active?: boolean }): Promise<AuthUser> {
    return request<AuthUser>(`/api/users/${id}`, jsonInit("PATCH", patch));
  },
  resetPassword(id: string, new_password: string, must_change_password = true): Promise<AuthUser> {
    return request<AuthUser>(`/api/users/${id}/reset-password`, jsonInit("POST", { new_password, must_change_password }));
  },
  deleteUser(id: string): Promise<void> {
    return request<void>(`/api/users/${id}`, { method: "DELETE" });
  },
  adjustCredits(id: string, delta: number, note: string): Promise<AuthUser> {
    return request<AuthUser>(`/api/users/${id}/credits`, jsonInit("POST", { delta, note }));
  },
  userLedger(id: string, limit = 200): Promise<CreditLedgerEntry[]> {
    return request<CreditLedgerEntry[]>(`/api/users/${id}/credits/ledger?limit=${limit}`);
  },
  myCredits(): Promise<CreditStatus> {
    return request<CreditStatus>("/api/credits/me");
  },
  myLedger(limit = 100): Promise<CreditLedgerEntry[]> {
    return request<CreditLedgerEntry[]>(`/api/credits/ledger?limit=${limit}`);
  },
};

export const api = {
  getQueueStatus(): Promise<QueueStatus> {
    return request<QueueStatus>("/api/queue/status");
  },

  saveQueueSettings(input: QueueSettingsInput): Promise<QueueStatus> {
    return request<QueueStatus>("/api/queue/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input),
    });
  },

  pauseQueue(reason?: string): Promise<QueueStatus> {
    return request<QueueStatus>("/api/queue/pause", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason: reason || null }),
    });
  },

  resumeQueue(): Promise<QueueStatus> {
    return request<QueueStatus>("/api/queue/resume", { method: "POST" });
  },

  bulkResend(body: BulkResendRequest): Promise<BulkResendResult> {
    return request<BulkResendResult>("/api/emails/bulk-resend", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  },

  getHealth(): Promise<SystemHealthResponse> {
    return request<SystemHealthResponse>("/api/health");
  },

  recheckRendererHealth(): Promise<RendererHealth> {
    return request<RendererHealth>("/api/health/renderer", { method: "POST" });
  },

  getDashboard(): Promise<DashboardSummary> {
    return request<DashboardSummary>("/api/dashboard");
  },

  getSmtpSettings(): Promise<SmtpSettings> {
    return request<SmtpSettings>("/api/settings/smtp");
  },

  getBusinessProfile(): Promise<BusinessProfile> {
    return request<BusinessProfile>("/api/settings/business-profile");
  },

  saveBusinessProfile(payload: BusinessProfile): Promise<BusinessProfile> {
    return request<BusinessProfile>("/api/settings/business-profile", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  listBillingProfiles(): Promise<BillingProfile[]> {
    return request<BillingProfile[]>("/api/billing-profiles");
  },

  createBillingProfile(payload: BillingProfilePayload): Promise<BillingProfile> {
    return request<BillingProfile>("/api/billing-profiles", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  updateBillingProfile(profileId: string, payload: BillingProfilePayload): Promise<BillingProfile> {
    return request<BillingProfile>(`/api/billing-profiles/${profileId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  async deleteBillingProfile(profileId: string): Promise<void> {
    await rawFetch(`/api/billing-profiles/${profileId}`, { method: "DELETE" });
  },

  saveSmtpSettings(payload: {
    smtp_host: string;
    smtp_port: number;
    security_mode: SecurityMode;
    username: string;
    password?: string;
    sender_name: string;
    sender_email: string;
  }): Promise<SmtpSettings> {
    return request<SmtpSettings>("/api/settings/smtp", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  testSmtpConnection(payload?: {
    smtp_host?: string;
    smtp_port?: number;
    security_mode?: SecurityMode;
    username?: string;
    password?: string;
    sender_name?: string;
    sender_email?: string;
  }): Promise<SmtpTestResult> {
    return request<SmtpTestResult>("/api/settings/smtp/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
  },

  listSmtpProviders(): Promise<ProviderPreset[]> {
    return request<ProviderPreset[]>("/api/smtp-accounts/providers");
  },

  listSmtpAccounts(): Promise<SmtpAccount[]> {
    return request<SmtpAccount[]>("/api/smtp-accounts");
  },

  listSmtpAccountAuditLogs(): Promise<AccountAuditLog[]> {
    return request<AccountAuditLog[]>("/api/smtp-accounts/audit-logs");
  },

  createSmtpAccount(payload: SmtpAccountPayload): Promise<SmtpAccount> {
    return request<SmtpAccount>("/api/smtp-accounts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  updateSmtpAccount(accountId: string, payload: SmtpAccountPayload): Promise<SmtpAccount> {
    return request<SmtpAccount>(`/api/smtp-accounts/${accountId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  deleteSmtpAccount(accountId: string): Promise<void> {
    return request<void>(`/api/smtp-accounts/${accountId}`, {
      method: "DELETE",
    });
  },

  testSmtpAccount(
    accountId: string,
    payload?: Partial<SmtpAccountPayload>
  ): Promise<SmtpTestResult> {
    return request<SmtpTestResult>(`/api/smtp-accounts/${accountId}/test`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
  },

  resumeSmtpAccount(accountId: string): Promise<SmtpAccount> {
    return request<SmtpAccount>(`/api/smtp-accounts/${accountId}/resume`, {
      method: "POST",
    });
  },

  async uploadSmtpAccountsCsv(file: File): Promise<SmtpAccountCsvImportResult> {
    const form = new FormData();
    form.append("file", file);
    return request<SmtpAccountCsvImportResult>("/api/smtp-accounts/import-csv", {
      method: "POST",
      body: form,
    });
  },

  listOrders(
    filters?: {
      status?: string;
      search?: string;
      date_from?: string;
      date_to?: string;
      smtp_account_id?: string;
    } & ListPaging
  ): Promise<Page<OrderListItem>> {
    const params = new URLSearchParams();
    if (filters?.status) params.set("status", filters.status);
    if (filters?.search) params.set("search", filters.search);
    if (filters?.date_from) params.set("date_from", filters.date_from);
    if (filters?.date_to) params.set("date_to", filters.date_to);
    if (filters?.smtp_account_id) params.set("smtp_account_id", filters.smtp_account_id);
    applyListParams(params, filters);
    const qs = params.toString();
    return requestPage<OrderListItem>(`/api/orders${qs ? `?${qs}` : ""}`);
  },

  buildOrdersExportUrl(filters?: {
    status?: string;
    search?: string;
    date_from?: string;
    date_to?: string;
    smtp_account_id?: string;
  }): string {
    const params = new URLSearchParams();
    if (filters?.status) params.set("status", filters.status);
    if (filters?.search) params.set("search", filters.search);
    if (filters?.date_from) params.set("date_from", filters.date_from);
    if (filters?.date_to) params.set("date_to", filters.date_to);
    if (filters?.smtp_account_id) params.set("smtp_account_id", filters.smtp_account_id);
    applyListParams(params, filters);
    const qs = params.toString();
    return `/api/orders/export.csv${qs ? `?${qs}` : ""}`;
  },

  bulkCancelOrders(orderIds: string[], reason: string): Promise<BulkCancelResult> {
    return request<BulkCancelResult>("/api/orders/bulk-cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ order_ids: orderIds, reason }),
    });
  },

  updateOrderSmtpAccount(
    orderId: string,
    smtpAccountId: string,
    reason?: string
  ): Promise<OrderDetail> {
    return request<OrderDetail>(`/api/orders/${orderId}/smtp-account`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ smtp_account_id: smtpAccountId, reason }),
    });
  },

  getOrderDetail(orderId: string): Promise<OrderDetail> {
    return request<OrderDetail>(`/api/orders/${orderId}`);
  },

  updateOrderContact(orderId: string, payload: OrderContactUpdatePayload): Promise<OrderDetail> {
    return request<OrderDetail>(`/api/orders/${orderId}/contact`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  updateOrderAmounts(orderId: string, payload: OrderAmountsUpdatePayload): Promise<OrderDetail> {
    return request<OrderDetail>(`/api/orders/${orderId}/amounts`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  createNewInvoiceVersion(
    orderId: string,
    payload?: CreateInvoiceVersionPayload
  ): Promise<OrderDetail> {
    return request<OrderDetail>(`/api/orders/${orderId}/new-invoice-version`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
  },

  cancelOrder(orderId: string, reason: string): Promise<OrderDetail> {
    return request<OrderDetail>(`/api/orders/${orderId}/cancel`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason }),
    });
  },

  updateOrderRenderPreference(
    orderId: string,
    useActiveTemplate: boolean
  ): Promise<OrderDetail> {
    return request<OrderDetail>(`/api/orders/${orderId}/render-preference`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ use_active_template: useActiveTemplate }),
    });
  },

  getInvoicePreview(orderId: string, useActive?: boolean): Promise<InvoicePreview> {
    const qs = useActive === undefined ? "" : `?use_active=${useActive ? "true" : "false"}`;
    return request<InvoicePreview>(`/api/orders/${orderId}/invoice-preview${qs}`);
  },

  regenerateInvoicePreview(orderId: string): Promise<InvoicePreview> {
    return request<InvoicePreview>(`/api/orders/${orderId}/regenerate-preview`, {
      method: "POST",
    });
  },

  getEmailHistory(
    filters?: {
      status?: string;
      search?: string;
      date_from?: string;
      date_to?: string;
      smtp_account_id?: string;
      provider?: string;
    } & ListPaging
  ): Promise<Page<EmailJob>> {
    const params = new URLSearchParams();
    if (filters?.status) params.set("status", filters.status);
    if (filters?.search) params.set("search", filters.search);
    if (filters?.date_from) params.set("date_from", filters.date_from);
    if (filters?.date_to) params.set("date_to", filters.date_to);
    if (filters?.smtp_account_id) params.set("smtp_account_id", filters.smtp_account_id);
    if (filters?.provider) params.set("provider", filters.provider);
    applyListParams(params, filters);
    const qs = params.toString();
    return requestPage<EmailJob>(`/api/emails/history${qs ? `?${qs}` : ""}`);
  },

  buildEmailHistoryExportUrl(filters?: {
    status?: string;
    search?: string;
    date_from?: string;
    date_to?: string;
    smtp_account_id?: string;
    provider?: string;
  }): string {
    const params = new URLSearchParams();
    if (filters?.status) params.set("status", filters.status);
    if (filters?.search) params.set("search", filters.search);
    if (filters?.date_from) params.set("date_from", filters.date_from);
    if (filters?.date_to) params.set("date_to", filters.date_to);
    if (filters?.smtp_account_id) params.set("smtp_account_id", filters.smtp_account_id);
    if (filters?.provider) params.set("provider", filters.provider);
    applyListParams(params, filters);
    const qs = params.toString();
    return `/api/emails/history/export.csv${qs ? `?${qs}` : ""}`;
  },

  resendFromHistory(jobId: string): Promise<EmailJob> {
    return request<EmailJob>(`/api/emails/${jobId}/resend`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
  },

  dispatchQueuedEmails(): Promise<DispatchQueuedResult> {
    return request<DispatchQueuedResult>("/api/emails/dispatch-queued", {
      method: "POST",
    });
  },

  sendBatch(
    idempotencyKey: string,
    orderIds?: string[],
    invoiceOutput?: InvoiceOutputFormat,
    useActiveTemplate?: boolean,
    overrideAuthGate?: boolean
  ): Promise<SendBatchResponse> {
    return request<SendBatchResponse>("/api/emails/send-batch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        idempotency_key: idempotencyKey,
        order_ids: orderIds && orderIds.length > 0 ? orderIds : undefined,
        invoice_output: invoiceOutput || undefined,
        use_active_template: useActiveTemplate,
        override_auth_gate: overrideAuthGate || undefined,
      }),
    });
  },

  sendTestEmail(recipient?: string, smtpAccountId?: string): Promise<EmailJob> {
    return request<EmailJob>("/api/emails/send-test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        recipient: recipient || undefined,
        smtp_account_id: smtpAccountId || undefined,
      }),
    });
  },

  async uploadCsv(
    file: File,
    options?: {
      smtpAccountId?: string;
      templateVersionId?: string | null;
      outputFormat?: string | null;
      pinTemplate?: boolean;
    }
  ): Promise<ImportUploadResponse> {
    const form = new FormData();
    form.append("file", file);
    if (options?.smtpAccountId) form.append("smtp_account_id", options.smtpAccountId);
    if (options?.pinTemplate) form.append("pin_template", "true");
    if (options?.templateVersionId) form.append("template_version_id", options.templateVersionId);
    if (options?.outputFormat) form.append("output_format", options.outputFormat);
    return request<ImportUploadResponse>("/api/imports/upload", {
      method: "POST",
      body: form,
    });
  },

  updateImportBatchSmtpAccount(batchId: string, smtpAccountId: string): Promise<ImportCommitResponse> {
    return request<ImportCommitResponse>(`/api/imports/${batchId}/smtp-account`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ smtp_account_id: smtpAccountId }),
    });
  },

  updateImportBatchTemplate(
    batchId: string,
    templateVersionId: string | null,
    outputFormat: string | null
  ): Promise<ImportCommitResponse> {
    return request<ImportCommitResponse>(`/api/imports/${batchId}/template`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        template_version_id: templateVersionId || null,
        output_format: outputFormat || null,
      }),
    });
  },

  validateImport(
    batchId: string,
    columnMapping: Record<string, string | null>
  ): Promise<ImportValidateResponse> {
    return request<ImportValidateResponse>(`/api/imports/${batchId}/validate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ column_mapping: columnMapping }),
    });
  },

  commitImport(
    batchId: string,
    options?: {
      smtpAccountId?: string;
      templateVersionId?: string | null;
      outputFormat?: string | null;
      pinTemplate?: boolean;
    }
  ): Promise<ImportCommitResponse> {
    return request<ImportCommitResponse>(`/api/imports/${batchId}/commit`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        smtp_account_id: options?.smtpAccountId || undefined,
        template_version_id: options?.templateVersionId ?? undefined,
        output_format: options?.outputFormat ?? undefined,
        pin_template: options?.pinTemplate ?? undefined,
      }),
    });
  },

  getDeliverabilitySummary(): Promise<DeliverabilitySummary> {
    return request<DeliverabilitySummary>("/api/deliverability/summary");
  },

  runDeliverabilityChecks(payload: {
    dkim_selector?: string;
    run_live_auth?: boolean;
    ip_override?: string;
  }): Promise<DeliverabilitySummary> {
    return request<DeliverabilitySummary>("/api/deliverability/run-checks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  runInboxPlacementTest(waitSeconds = 20): Promise<DeliverabilitySummary> {
    return request<DeliverabilitySummary>("/api/deliverability/inbox-test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ wait_seconds: waitSeconds }),
    });
  },

  addSeedMailbox(payload: {
    provider: SeedProvider;
    email_address: string;
    imap_host: string;
    imap_port: number;
    security_mode: ImapSecurityMode;
    username: string;
    password: string;
    spam_folder?: string;
  }): Promise<SeedMailbox> {
    return request<SeedMailbox>("/api/deliverability/seeds", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  async deleteSeedMailbox(seedId: string): Promise<void> {
    await rawFetch(`/api/deliverability/seeds/${seedId}`, {
      method: "DELETE",
    });
  },

  testSeedMailbox(seedId: string): Promise<ImapTestResult> {
    return request<ImapTestResult>(`/api/deliverability/seeds/${seedId}/test`, {
      method: "POST",
    });
  },

  saveBounceMailbox(payload: {
    email_address: string;
    imap_host: string;
    imap_port: number;
    security_mode: ImapSecurityMode;
    username: string;
    password?: string;
    folder: string;
    use_verp: boolean;
  }): Promise<BounceMailbox> {
    return request<BounceMailbox>("/api/deliverability/bounce-mailbox", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  testBounceMailbox(): Promise<ImapTestResult> {
    return request<ImapTestResult>("/api/deliverability/bounce-mailbox/test", {
      method: "POST",
    });
  },

  pollBouncesNow(): Promise<BouncePollResult> {
    return request<BouncePollResult>("/api/deliverability/bounces/poll", {
      method: "POST",
    });
  },

  getAuthGateStatus(domains?: string[]): Promise<AuthGateCheck> {
    const qs =
      domains && domains.length > 0 ? `?domains=${encodeURIComponent(domains.join(","))}` : "";
    return request<AuthGateCheck>(`/api/deliverability/auth-gate${qs}`);
  },

  getFblSignals(limit = 50): Promise<DeliverabilitySignal[]> {
    return request<DeliverabilitySignal[]>(`/api/deliverability/hooks/fbl-signals?limit=${limit}`);
  },

  ingestArfComplaint(payload: {
    raw_report?: string;
    feedback_type?: string;
    recipient?: string;
    domain?: string;
    summary?: string;
  }): Promise<HookIngestResult> {
    return request<HookIngestResult>("/api/deliverability/hooks/arf", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  ingestFblSignal(payload: {
    provider: string;
    domain: string;
    signal_type: string;
    severity?: string;
    spam_rate?: number;
    recipient?: string;
    summary?: string;
  }): Promise<HookIngestResult> {
    return request<HookIngestResult>("/api/deliverability/hooks/fbl-signals", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  getAutomationOverview(): Promise<AutomationOverview> {
    return request<AutomationOverview>("/api/automation/overview");
  },

  runAutomationSweep(): Promise<{ dispatched: number; marked_unknown: number; requeued: number }> {
    return request("/api/automation/sweep", { method: "POST" });
  },

  retryDeadLetter(deadLetterId: string): Promise<{ job_id: string; state: string }> {
    return request(`/api/automation/dead-letters/${deadLetterId}/retry`, { method: "POST" });
  },

  cancelDeadLetter(deadLetterId: string): Promise<{ job_id: string; state: string }> {
    return request(`/api/automation/dead-letters/${deadLetterId}/cancel`, { method: "POST" });
  },

  resolveUnknownJob(
    jobId: string,
    decision: "MARK_ACCEPTED" | "RESEND"
  ): Promise<{ job_id: string; state: string }> {
    return request(`/api/automation/unknown/${jobId}/resolve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision }),
    });
  },

  saveRateLimit(payload: {
    scope: "domain" | "connection";
    key: string;
    tokens_per_minute: number;
    burst: number;
  }): Promise<RateLimitItem> {
    return request<RateLimitItem>("/api/automation/rate-limits", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  getSuppressions(): Promise<SuppressionPageData> {
    return request<SuppressionPageData>("/api/automation/suppressions");
  },

  addSuppression(payload: {
    address: string;
    reason: "manual" | "complaint" | "bounce";
    detail?: string;
  }): Promise<SuppressionEntry> {
    return request<SuppressionEntry>("/api/automation/suppressions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  async removeSuppression(suppressionId: string): Promise<void> {
    await rawFetch(`/api/automation/suppressions/${suppressionId}`, {
      method: "DELETE",
    });
  },

  getReconciliationReports(): Promise<ReconciliationReport[]> {
    return request<ReconciliationReport[]>("/api/automation/reconciliation");
  },

  runReconciliationNow(): Promise<ReconciliationReport> {
    return request<ReconciliationReport>("/api/automation/reconcile", { method: "POST" });
  },

  getTemplates(): Promise<TemplatesPageData> {
    return request<TemplatesPageData>("/api/templates");
  },

  async createTemplate(form: {
    name: string;
    description?: string;
    output_format?: InvoiceOutputFormat;
    file: File;
  }): Promise<InvoiceTemplate> {
    const body = new FormData();
    body.append("name", form.name);
    body.append("description", form.description || "");
    if (form.output_format) body.append("output_format", form.output_format);
    body.append("file", form.file);
    return request<InvoiceTemplate>("/api/templates", { method: "POST", body });
  },

  saveTemplateVersion(
    templateId: string,
    payload: {
      items_region: ItemsRegionConfig;
      field_mappings: TemplateFieldMapping[];
      output_format?: InvoiceOutputFormat | null;
      html_content?: string | null;
    }
  ): Promise<TemplateVersion> {
    return request<TemplateVersion>(`/api/templates/${templateId}/versions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  async getTemplateHtml(versionId: string): Promise<string> {
    const res = await rawFetch(`/api/templates/versions/${versionId}/html`);
    return res.text();
  },

  saveEmailBodySettings(payload: {
    default_invoice_output: InvoiceOutputFormat;
    custom_email_subject?: string | null;
    custom_email_html?: string | null;
    embed_invoice_image: boolean;
  }): Promise<EmailBodySettings> {
    return request<EmailBodySettings>("/api/templates/email-body", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  async uploadEmailBodyHtml(file: File): Promise<EmailBodySettings> {
    const body = new FormData();
    body.append("file", file);
    return request<EmailBodySettings>("/api/templates/email-body/upload", {
      method: "POST",
      body,
    });
  },

  activateTemplate(templateId: string, versionId?: string): Promise<InvoiceTemplate> {
    const qs = versionId ? `?version_id=${encodeURIComponent(versionId)}` : "";
    return request<InvoiceTemplate>(`/api/templates/${templateId}/activate${qs}`, {
      method: "POST",
    });
  },

  deactivateTemplates(): Promise<{ status: string }> {
    return request<{ status: string }>("/api/templates/deactivate", { method: "POST" });
  },

  async uploadTemplateFont(name: string, file: File): Promise<TemplateFont> {
    const body = new FormData();
    body.append("name", name);
    body.append("file", file);
    return request<TemplateFont>("/api/templates/fonts", { method: "POST", body });
  },
};
