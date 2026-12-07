// Shapes returned by the ScriptSmith API (backend/app/api). The server is the source of truth.

export type Status =
  | "received"
  | "processing"
  | "awaiting_review"
  | "approved"
  | "rejected"
  | "clarification_sent"
  | "failed";

export const ACTIVE: Status[] = ["received", "processing"];
export const FINISHED: Status[] = ["approved", "rejected", "clarification_sent", "failed"];

export type ParamValue = string | number;

export interface FieldValue {
  value: ParamValue | null;
  confidence: number;
  source: string;
  flagged: boolean;
  note: string | null;
}
export type FieldMap = Record<string, FieldValue>;
export interface Extraction {
  shared: FieldMap;
  records: FieldMap[];
}

export interface RequestRow {
  run_id: string;
  status: Status;
  category: string | null;
  source_name: string | null;
  created_at: string;
  updated_at: string;
  row_count: number;
  flag_count: number;
  error: string | null;
  package_path: string | null;
  reviewer: string | null;
  decision: string | null;
  decided_at: string | null;
}

export interface RequestList {
  total: number;
  items: RequestRow[];
}

export interface EmailContent {
  subject: string;
  sender: string;
  received_at: string | null;
  message_id: string | null;
  format: "eml" | "msg" | "pasted";
  body_text: string;
}

export interface ImageInfo {
  index: number;
  width: number;
  height: number;
  name: string;
}

export interface Skipped {
  kind: string;
  name: string;
  reason: string;
}

export interface Classification {
  category: string;
  confidence: number;
  explanation: string;
  ai_directed_text: string[];
}

export interface CheckResult {
  rule: string;
  passed: boolean;
  detail: string;
}
export interface StaticReport {
  sql_sha256: string;
  checks: CheckResult[];
  passed: boolean;
}
export interface SandboxReport {
  sql_sha256: string;
  expected_rows: number;
  actual_rows: number;
  before: Record<string, unknown>[];
  after: Record<string, unknown>[];
  error: string | null;
  passed: boolean;
}

export interface Draft {
  subject: string;
  body: string;
}

export interface DecisionRow {
  id: number;
  run_id: string;
  ts: string;
  reviewer: string;
  kind: string;
  reason: string | null;
  note: string | null;
  edits: { record: number | null; field: string; value: ParamValue }[];
  outcome: string;
  detail: string | null;
}

export interface QueuedDetail {
  run_id: string;
  status: Status;
  queued: true;
  request: RequestRow;
}

export interface FullDetail {
  run_id: string;
  status: Status;
  queued: false;
  request: RequestRow;
  email: EmailContent | null;
  images: ImageInfo[];
  skipped: Skipped[];
  parse_warnings: string[];
  classification: Classification | null;
  extraction: Extraction;
  flags: string[];
  sql: string | null;
  build_problems: string[];
  static_report: StaticReport | null;
  sandbox_report: SandboxReport | null;
  can_approve: boolean;
  blocked_reason: string | null;
  edits_left: number | null;
  waiting_for_decision: boolean;
  clarification_draft: Draft | null;
  package_ready: boolean;
  error: string | null;
  decisions: DecisionRow[];
}

export type RunDetail = QueuedDetail | FullDetail;

export interface StepEvent {
  seq: number;
  ts: string;
  node: string;
  level: string;
  message: string;
}

export interface FieldDef {
  name: string;
  type: string;
  role: string;
  column: string;
  required: boolean;
  pattern: string | null;
  values: string[] | null;
}

export interface Template {
  name: string;
  title: string;
  description: string;
  target_table: string;
  approved_tables: string[];
  expected_rows: string;
  has_sql_template: boolean;
  record_fields: FieldDef[];
  shared_fields: FieldDef[];
}

export interface AppConfig {
  confidence_threshold: number;
  teams: { configured: boolean; enabled: boolean };
  langfuse: { enabled: boolean; capture_content: boolean };
  claude_configured: boolean;
  model: string;
  limits: { max_upload_mb: number; max_upload_images: number };
  folders: { runs: string; database: string };
}

export interface FieldEdit {
  record: number | null;
  field: string;
  value: ParamValue;
}

export type DecisionBody =
  | { decision: "approve"; reviewer: string }
  | { decision: "edit"; reviewer: string; edits: FieldEdit[] }
  | { decision: "reject"; reviewer: string; reason: string }
  | { decision: "clarify"; reviewer: string; note: string };
