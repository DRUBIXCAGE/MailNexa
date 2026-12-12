export type SecurityMode = "STARTTLS" | "SSL_TLS" | "NONE";

export interface SmtpSettings {
  smtp_host: string;
  smtp_port: number;
  security_mode: SecurityMode;
  username: string;
  has_password: boolean;
  sender_name: string;
  sender_email: string;
  is_configured: boolean;
  last_test_status: string | null;
  last_test_message: string | null;
  last_tested_at: string | null;
}

export interface BusinessProfile {
  business_name: string;
  business_email: string;
  business_phone: string;
  business_address: string;
  business_tax_id: string;
  business_gstin: string;
  payment_method: string;
  bank_name: string;
  bank_account_number: string;
  routing_number: string;
  bank_ifsc: string;
  swift_code: string;
  payment_link: string;
  upi_id: string;
  payment_instructions: string;
}

export interface BillingProfile {
  id: string;
  profile_name: string;
  business_name: string;
  business_email: string;
  business_phone: string;
  business_address: string;
  tax_id: string;
  payment_method: string;
  bank_name: string;
  bank_account_number: string;
  routing_number: string;
  swift_code: string;
  payment_link: string;
  payment_instructions: string;
  default_tax_label: string;
  is_default: boolean;
  smtp_account_ids: string[];
  connected_smtp_names: string[];
  created_at: string;
  updated_at: string;
}

export interface BillingProfilePayload {
  profile_name: string;
  business_name: string;
  business_email: string;
  business_phone: string;
  business_address: string;
  tax_id: string;
  payment_method: string;
  bank_name: string;
  bank_account_number: string;
  routing_number: string;
  swift_code: string;
  payment_link: string;
  payment_instructions: string;
  default_tax_label: string;
  is_default: boolean;
  smtp_account_ids: string[];
}

export interface ProviderPreset {
  key: string;
  label: string;
  default_host: string;
  default_port: number;
  default_security_mode: SecurityMode;
  username_hint: string;
  hint: string;
  requires_region: boolean;
  default_username: string;
}

export interface SmtpAccount {
  id: string;
  name: string;
  client_key?: string | null;
  provider: string;
  provider_label: string;
  aws_region: string | null;
  smtp_host: string;
  smtp_port: number;
  security_mode: SecurityMode;
  username: string;
  has_password: boolean;
  masked_password: string;
  sender_name: string;
  sender_email: string;
  sender_domain: string;
  per_minute_limit: number;
  daily_limit: number;
  sent_last_minute: number;
  sent_today: number;
  sent_total: number;
  accepted_total: number;
  failed_total: number;
  status: string;
  paused_reason: string | null;
  cooling_until: string | null;
  cooldown_until?: string | null;
  consecutive_failures?: number;
  is_default: boolean;
  billing_profile_id?: string | null;
  billing_profile_name?: string | null;
  last_test_status: string | null;
  last_test_message: string | null;
  last_tested_at: string | null;
  created_at: string;
}

export interface SmtpAccountPayload {
  name: string;
  client_key?: string | null;
  provider: string;
  aws_region?: string | null;
  smtp_host: string;
  smtp_port: number;
  security_mode: SecurityMode;
  username: string;
  password?: string;
  sender_name: string;
  sender_email: string;
  per_minute_limit: number;
  daily_limit: number;
  is_default?: boolean;
  billing_profile_id?: string | null;
}

export interface AccountAuditLog {
  id: string;
  account_id: string | null;
  account_label: string;
  action: string;
  detail: string | null;
  created_at: string;
}

export interface SmtpAccountCsvImportResult {
  import_batch_id: string;
  filename: string;
  imported_count: number;
  rejected_count: number;
  accounts: SmtpAccount[];
  rejected_preview: {
    row_number: number;
    raw_data: Record<string, string>;
    errors: { field: string; message: string }[];
  }[];
}

export interface BulkCancelResult {
  cancelled_count: number;
  skipped_count: number;
  cancelled_order_numbers: string[];
  skipped_order_numbers: string[];
}

export interface ServiceHealthItem {
  status: string;
  detail: string;
}

export interface RendererHealth {
  available: boolean;
  html_pdf_ok: boolean;
  pdf_image_ok: boolean;
  engine: string;
  detail: string;
  checked_at: string | null;
  api?: ServiceHealthItem;
  worker?: ServiceHealthItem;
  redis?: ServiceHealthItem;
}

export interface SystemHealthResponse {
  status: string;
  api: ServiceHealthItem;
  redis: ServiceHealthItem;
  worker: ServiceHealthItem;
  renderer: RendererHealth;
}

export interface DispatchQueuedResult {
  queued_found: number;
  dispatched: number;
  mode: string;
  detail: string;
}

export interface SmtpTestResult {
  success: boolean;
  message: string;
  smtp_code: number | null;
  smtp_response: string | null;
  tested_at: string;
}

export interface SmtpAccountSendout {
  id: string;
  name: string;
  provider_label: string;
  sender_email: string;
  sender_domain: string;
  status: string;
  per_minute_limit: number;
  daily_limit: number;
  sent_last_minute: number;
  sent_today: number;
  sent_total: number;
  accepted_total: number;
  failed_total: number;
}

export interface DashboardSummary {
  total_orders: number;
  ready_to_send: number;
  in_progress: number;
  accepted_emails: number;
  rejected_or_failed_emails: number;
  cancelled_orders?: number;
  smtp_configured: boolean;
  smtp_host: string;
  smtp_port: number;
  security_mode: string;
  sender_email: string;
  last_test_status: string | null;
  last_test_message: string | null;
  last_tested_at: string | null;
  renderer_available?: boolean;
  renderer_html_pdf_ok?: boolean;
  renderer_pdf_image_ok?: boolean;
  renderer_engine?: string;
  renderer_detail?: string;
  renderer_checked_at?: string | null;
  api_status?: string;
  worker_status?: string;
  worker_detail?: string;
  redis_status?: string;
  redis_detail?: string;
  smtp_sendouts?: SmtpAccountSendout[];
}

export interface OrderListItem {
  id: string;
  order_number: string;
  invoice_number: string | null;
  invoice_version?: number;
  customer_name: string;
  customer_email: string;
  product_summary: string;
  items_count: number;
  currency: string;
  grand_total: string;
  order_status: string;
  send_status: string;
  order_date: string | null;
  cancelled_at?: string | null;
  cancel_reason?: string | null;
  use_active_template?: boolean;
  recorded_template_version_id?: string | null;
  recorded_template_label?: string;
  recorded_output_format?: string;
  active_template_version_id?: string | null;
  active_template_label?: string;
  active_output_format?: string;
  effective_template_label?: string;
  effective_output_format?: string;
  template_differs_from_active?: boolean;
  import_batch_id?: string | null;
  batch_filename?: string | null;
  smtp_account_id?: string | null;
  smtp_account_name?: string | null;
  smtp_provider?: string | null;
  smtp_sender_email?: string | null;
  smtp_sender_domain?: string | null;
  billing_profile_id?: string | null;
  billing_profile_name?: string | null;
  created_at: string;
}

export interface OrderAuditLog {
  id: string;
  action: string;
  field_name: string;
  old_value: string | null;
  new_value: string | null;
  reason: string | null;
  created_at: string;
}

export interface OrderDetail {
  id: string;
  order_number: string;
  invoice_number: string | null;
  invoice_version: number;
  customer_name: string;
  customer_email: string;
  customer_address: string | null;
  customer_company?: string | null;
  customer_phone?: string | null;
  customer_tax_id?: string | null;
  po_number?: string | null;
  payment_terms?: string | null;
  due_date?: string | null;
  tax_label?: string;
  invoice_notes?: string | null;
  source_order_reference: string | null;
  order_date: string | null;
  currency: string;
  subtotal: string;
  tax: string;
  discount: string;
  shipping: string;
  grand_total: string;
  order_status: string;
  send_status: string;
  generation_status: string;
  cancelled_at: string | null;
  cancel_reason: string | null;
  use_active_template?: boolean;
  recorded_template_version_id?: string | null;
  recorded_template_label?: string;
  recorded_output_format?: string;
  active_template_version_id?: string | null;
  active_template_label?: string;
  active_output_format?: string;
  effective_template_label?: string;
  effective_output_format?: string;
  template_differs_from_active?: boolean;
  import_batch_id?: string | null;
  batch_filename?: string | null;
  smtp_account_id?: string | null;
  smtp_account_name?: string | null;
  smtp_provider?: string | null;
  smtp_sender_email?: string | null;
  smtp_sender_domain?: string | null;
  billing_profile_id?: string | null;
  billing_profile_name?: string | null;
  created_at: string;
  items: OrderItem[];
  audit_logs: OrderAuditLog[];
}

export interface OrderItemInput {
  product_name: string;
  quantity: string;
  unit_price: string;
}

export interface OrderContactUpdatePayload {
  customer_name: string;
  customer_email: string;
  customer_address?: string | null;
  customer_company?: string | null;
  customer_phone?: string | null;
  customer_tax_id?: string | null;
  po_number?: string | null;
  payment_terms?: string | null;
  due_date?: string | null;
  tax_label?: string | null;
  invoice_notes?: string | null;
  billing_profile_id?: string | null;
  reason?: string | null;
}

export interface OrderAmountsUpdatePayload {
  items: OrderItemInput[];
  tax: string;
  discount: string;
  shipping: string;
  currency?: string | null;
  reason?: string | null;
}

export interface CreateInvoiceVersionPayload {
  customer_name?: string | null;
  customer_email?: string | null;
  customer_address?: string | null;
  items?: OrderItemInput[] | null;
  tax?: string | null;
  discount?: string | null;
  shipping?: string | null;
  currency?: string | null;
  reason?: string | null;
}

export interface OrderItem {
  id: string;
  product_name: string;
  quantity: string;
  unit_price: string;
  line_total: string;
  position: number;
}

export interface InvoicePreview {
  order_id: string;
  order_number: string;
  invoice_number: string;
  invoice_version?: number;
  issued_at: string;
  sender_name: string;
  sender_email: string;
  customer_name: string;
  customer_email: string;
  customer_address: string | null;
  customer_company?: string | null;
  customer_phone?: string | null;
  customer_tax_id?: string | null;
  po_number?: string | null;
  payment_terms?: string | null;
  due_date?: string | null;
  tax_label?: string;
  invoice_notes?: string | null;
  source_order_reference: string | null;
  order_date: string | null;
  currency: string;
  subtotal: string;
  tax: string;
  discount: string;
  shipping: string;
  grand_total: string;
  send_status: string;
  template_label?: string;
  output_format?: string;
  use_active_template?: boolean;
  preview_uses_active_template?: boolean;
  recorded_template_version_id?: string | null;
  recorded_template_label?: string;
  recorded_output_format?: string;
  active_template_version_id?: string | null;
  active_template_label?: string;
  active_output_format?: string;
  template_differs_from_active?: boolean;
  items: OrderItem[];
}

export interface EmailJob {
  id: string;
  batch_id: string | null;
  order_id: string | null;
  order_number: string | null;
  order_status?: string | null;
  invoice_number: string | null;
  smtp_account_id?: string | null;
  smtp_account_name?: string | null;
  smtp_provider?: string | null;
  sender_email?: string | null;
  is_test_email: boolean;
  recipient: string;
  state: string;
  smtp_code: number | null;
  smtp_response: string | null;
  message_id: string | null;
  envelope_token: string | null;
  template_version_id?: string | null;
  template_label?: string | null;
  output_format?: string | null;
  error_detail: string | null;
  bounce_type: string | null;
  bounce_code: string | null;
  bounce_detail: string | null;
  bounced_at: string | null;
  queued_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface SendBatchResponse {
  batch_id: string;
  idempotency_key: string;
  already_submitted: boolean;
  total_jobs: number;
  jobs: EmailJob[];
}

export interface ImportUploadResponse {
  batch_id: string;
  filename: string;
  smtp_account_id?: string | null;
  smtp_account_name?: string | null;
  smtp_sender_email?: string | null;
  template_version_id?: string | null;
  template_label?: string;
  output_format?: string | null;
  effective_output_format?: string;
  template_pinned?: boolean;
  headers: string[];
  suggested_mapping: Record<string, string | null>;
  sample_rows: Record<string, string>[];
  total_rows: number;
}

export interface RowError {
  field: string;
  message: string;
}

export interface RejectedRow {
  row_number: number;
  raw_data: Record<string, string>;
  errors: RowError[];
}

export interface GroupedItemPreview {
  product_name: string;
  quantity: string;
  unit_price: string;
  line_total: string;
}

export interface GroupedOrderPreview {
  customer_name: string;
  customer_email: string;
  address: string | null;
  source_order_reference: string | null;
  order_date: string | null;
  currency: string;
  subtotal: string;
  tax: string;
  discount: string;
  shipping: string;
  grand_total: string;
  items: GroupedItemPreview[];
}

export interface ImportValidateResponse {
  batch_id: string;
  status: string;
  smtp_account_id?: string | null;
  smtp_account_name?: string | null;
  smtp_sender_email?: string | null;
  template_version_id?: string | null;
  template_label?: string;
  output_format?: string | null;
  effective_output_format?: string;
  template_pinned?: boolean;
  total_rows: number;
  valid_rows: number;
  rejected_rows: number;
  missing_required_fields: string[];
  rejected_preview: RejectedRow[];
  grouped_orders: GroupedOrderPreview[];
  email_corrections?: EmailCorrection[];
}

export interface EmailCorrection {
  row_number: number;
  original: string;
  corrected: string;
  reason: string;
}

export interface ImportCommitResponse {
  batch_id: string;
  status: string;
  smtp_account_id?: string | null;
  smtp_account_name?: string | null;
  smtp_sender_email?: string | null;
  template_version_id?: string | null;
  template_label?: string;
  output_format?: string | null;
  effective_output_format?: string;
  template_pinned?: boolean;
  created_orders: number;
  already_committed: boolean;
}

export type ImapSecurityMode = "SSL_TLS" | "STARTTLS" | "NONE";
export type SeedProvider = "GMAIL" | "OUTLOOK" | "YAHOO" | "OTHER";

export interface SeedMailbox {
  id: string;
  provider: SeedProvider;
  email_address: string;
  imap_host: string;
  imap_port: number;
  security_mode: ImapSecurityMode;
  username: string;
  has_password: boolean;
  spam_folder: string | null;
  is_active: boolean;
  last_test_status: string | null;
  last_test_message: string | null;
  last_tested_at: string | null;
}

export interface BounceMailbox {
  is_configured: boolean;
  email_address: string;
  imap_host: string;
  imap_port: number;
  security_mode: ImapSecurityMode;
  username: string;
  has_password: boolean;
  folder: string;
  use_verp: boolean;
  last_poll_status: string | null;
  last_poll_message: string | null;
  last_polled_at: string | null;
}

export interface AuthResult {
  id: string;
  domain: string;
  dkim_selector: string | null;
  spf: string;
  dkim: string;
  dmarc: string;
  spf_aligned: boolean | null;
  dkim_aligned: boolean | null;
  alignment: string;
  source: string;
  raw: Record<string, unknown>;
  created_at: string;
}

export interface BlocklistCheck {
  id: string;
  run_id: string;
  target_type: string;
  target: string;
  list_name: string;
  list_zone: string;
  listed: boolean;
  status: string;
  response_text: string | null;
  created_at: string;
}

export interface InboxTest {
  id: string;
  run_id: string;
  seed_mailbox_id: string | null;
  provider: string;
  seed_address: string;
  placement: string;
  folder_found: string | null;
  message_id: string | null;
  auth_results_raw: string | null;
  error_detail: string | null;
  created_at: string;
}

export interface RiskSignal {
  category: string;
  severity: string;
  observation: string;
  fix: string;
}

export interface RiskAssessment {
  level: "LOW" | "MODERATE" | "HIGH" | "CRITICAL" | string;
  disclaimer: string;
  signals: RiskSignal[];
  evaluated_at: string;
}

export interface BouncedJob {
  id: string;
  order_number: string | null;
  recipient: string;
  bounce_type: string | null;
  bounce_code: string | null;
  bounce_detail: string | null;
  bounced_at: string | null;
}

export interface DeliverabilitySummary {
  domain: string | null;
  smtp_host: string | null;
  risk: RiskAssessment;
  preferred_auth: AuthResult | null;
  latest_dns_auth: AuthResult | null;
  latest_live_auth: AuthResult | null;
  blocklists: BlocklistCheck[];
  inbox_tests: InboxTest[];
  recent_bounces: BouncedJob[];
  seed_mailboxes: SeedMailbox[];
  bounce_mailbox: BounceMailbox;
}

export interface DomainAuthGateItem {
  domain: string;
  passed: boolean;
  override_allowed: boolean;
  spf_status: string;
  dkim_status: string;
  dmarc_status: string;
  alignment_status: string;
  source: string | null;
  stale: boolean;
  checked_at: string | null;
  reasons: string[];
  recommended_fix: string | null;
}

export interface AuthGateCheck {
  auth_gate_enabled: boolean;
  override_allowed: boolean;
  all_passed: boolean;
  domains: DomainAuthGateItem[];
}

export interface DeliverabilitySignal {
  id: string;
  provider: string;
  domain: string;
  signal_type: string;
  recipient: string | null;
  severity: string;
  summary: string | null;
  raw_payload: Record<string, unknown>;
  created_at: string;
}

export interface HookIngestResult {
  suppressed_addresses: string[];
  signal: DeliverabilitySignal;
}

export interface ImapTestResult {
  success: boolean;
  message: string;
  tested_at: string;
}

export interface BouncePollResult {
  scanned: number;
  matched: number;
  matched_job_ids: string[];
  polled_at: string;
}

export interface AutomationJob {
  id: string;
  order_number: string | null;
  recipient: string;
  state: string;
  attempt_count: number;
  max_attempts: number;
  next_attempt_at: string | null;
  lease_until: string | null;
  error_detail: string | null;
  queued_at: string;
  started_at: string | null;
}

export interface DeadLetterItem {
  id: string;
  job_id: string;
  order_number: string | null;
  recipient: string;
  last_error: string;
  attempts: number;
  resolution: string | null;
  resolved_at: string | null;
  created_at: string;
}

export interface RateLimitItem {
  id: string;
  scope: "domain" | "connection";
  key: string;
  tokens_per_minute: number;
  burst: number;
  tokens: string;
  updated_at: string;
}

export interface AutomationOverview {
  in_flight_count: number;
  retrying_count: number;
  unknown_count: number;
  open_dead_letter_count: number;
  undispatched_outbox_count: number;
  in_flight_jobs: AutomationJob[];
  retrying_jobs: AutomationJob[];
  unknown_jobs: AutomationJob[];
  dead_letters: DeadLetterItem[];
  rate_limits: RateLimitItem[];
}

export interface SuppressionEntry {
  id: string;
  address: string;
  reason: string;
  detail: string | null;
  created_by: string;
  created_at: string;
}

export interface SuppressionAuditLog {
  id: string;
  address: string;
  action: string;
  reason: string;
  actor: string;
  detail: string | null;
  created_at: string;
}

export interface SuppressionPageData {
  entries: SuppressionEntry[];
  audit_logs: SuppressionAuditLog[];
}

export interface ReconciliationReport {
  id: string;
  report_date: string;
  total_orders: number;
  sent_count: number;
  accepted_count: number;
  bounced_count: number;
  suppressed_count: number;
  failed_count: number;
  pending_count: number;
  cancelled_count?: number;
  unknown_count: number;
  stuck_count: number;
  dead_letter_count: number;
  missing_invoice_count: number;
  details_json: {
    flagged_orders?: {
      order_number: string;
      issue: string;
      state?: string;
      detail: string;
    }[];
  };
  created_at: string;
}

export interface ItemsRegionConfig {
  y_start: number;
  row_height: number;
  max_rows: number;
  overflow_to_continuation: boolean;
}

export interface TemplateFieldMapping {
  id?: string;
  field_key: string;
  label: string;
  x: number;
  y: number;
  width: number;
  height: number;
  font_family: string;
  font_size: number;
  color_hex: string;
  align: "left" | "center" | "right";
  is_item_column: boolean;
}

export type InvoiceOutputFormat = "pdf_text" | "pdf_image";

export interface TemplateVersion {
  id: string;
  template_id: string;
  version_number: number;
  template_format: "overlay" | "html" | string;
  output_format: InvoiceOutputFormat | null;
  background_filename: string;
  background_mime: string;
  page_width: number;
  page_height: number;
  items_region_json: ItemsRegionConfig;
  validation_warnings: string[];
  warnings?: string[];
  field_mappings: TemplateFieldMapping[];
  created_at: string;
}

export interface EmailBodySettings {
  default_invoice_output: InvoiceOutputFormat;
  custom_email_subject: string | null;
  custom_email_html: string | null;
  embed_invoice_image: boolean;
  warnings: string[];
}

export interface InvoiceTemplate {
  id: string;
  name: string;
  description: string | null;
  is_active: boolean;
  active_version_id: string | null;
  warnings?: string[];
  versions: TemplateVersion[];
  created_at: string;
  updated_at: string;
}

export interface TemplateFont {
  id: string;
  name: string;
  family_key: string;
  created_at: string;
}

export interface DynamicFieldDef {
  key: string;
  label: string;
  is_item_column: boolean;
}

export interface TemplatesPageData {
  templates: InvoiceTemplate[];
  fonts: TemplateFont[];
  available_fields: DynamicFieldDef[];
  email_settings: EmailBodySettings;
}

export interface QueueSettings {
  paused: boolean;
  paused_reason: string | null;
  paused_at: string | null;
  pace_ms: number;
  default_per_minute_limit: number;
  default_daily_limit: number;
  max_attempts: number;
  retry_base_seconds: number;
  retry_max_seconds: number;
  window_enabled: boolean;
  window_start: string;
  window_end: string;
  window_tz: string;
  auto_fix_emails: boolean;
  contact_telegram: string | null;
  contact_whatsapp: string | null;
  credits_note: string | null;
}

export type QueueSettingsInput = Omit<QueueSettings, "paused" | "paused_reason" | "paused_at"> & {
  apply_limits_to_all_accounts: boolean;
};

export interface QueueStatus {
  settings: QueueSettings;
  held: boolean;
  hold_reason: string | null;
  window_open: boolean;
  next_window_open: string | null;
  queued: number;
  scheduled: number;
  retrying: number;
  sending: number;
  accounts_updated: number | null;
}

export interface BulkResendRequest {
  idempotency_key: string;
  job_ids?: string[];
  order_ids?: string[];
  smtp_account_id?: string | null;
  invoice_output?: InvoiceOutputFormat | null;
  use_active_template?: boolean | null;
  custom_subject?: string | null;
  scheduled_at?: string | null;
  recipient_overrides?: Record<string, string>;
  remove_from_suppression?: boolean;
  dry_run?: boolean;
}

export interface BulkResendItem {
  order_id: string | null;
  order_number: string | null;
  recipient: string;
  current_state: string;
  action: "send" | "skip";
  reason: string | null;
  issues: string[];
  supersedes: number;
  new_recipient: string | null;
  job_id: string | null;
}

export interface BulkResendResult {
  dry_run: boolean;
  already_submitted: boolean;
  batch_id: string | null;
  total_selected: number;
  will_send: number;
  skipped: number;
  items: BulkResendItem[];
}

export type UserRole = "superadmin" | "user";

export interface AuthUser {
  id: string;
  email: string;
  name: string;
  role: UserRole;
  is_active: boolean;
  must_change_password: boolean;
  last_login_at: string | null;
  created_at: string;
  locked_until: string | null;
  credit_balance: number;
}

export type CreditKind = "topup" | "deduct" | "send";

export interface CreditLedgerEntry {
  id: string;
  delta: number;
  balance_after: number;
  kind: CreditKind;
  note: string | null;
  created_at: string;
}

export interface CreditStatus {
  unlimited: boolean;
  balance: number;
  reserved: number;
  available: number;
  contact_telegram: string | null;
  contact_whatsapp: string | null;
  credits_note: string | null;
}

export interface UserCreateInput {
  email: string;
  name: string;
  password: string;
  must_change_password: boolean;
}
