// DTOs mirroring CONTRACT.md §2–§3. Keep in sync with the backend.

export type Role = "owner" | "admin" | "accountant" | "client";

export interface Membership {
  firm_id: string;
  firm_name: string;
  role: Role;
  client_workspace_id: string | null;
}

export interface Me {
  user: { id: string; email: string; full_name: string };
  active_firm: { id: string; name: string; role: Role } | null;
  memberships: Membership[];
  csrf_token: string;
}

export interface InvitationPreview {
  firm_name: string;
  email: string;
  role: Role;
  workspace_name?: string | null;
}

export interface Firm {
  id: string;
  name: string;
  slug: string;
  is_solo: boolean;
  created_at: string;
  counts: { members: number; workspaces: number; documents: number };
}

export interface FirmMember {
  user_id: string;
  email: string;
  full_name: string;
  role: Role;
  client_workspace_id: string | null;
  workspaces: { id: string; name: string }[];
}

export interface CreatedInvitation {
  id: string;
  email: string;
  role: Role;
  invite_url: string;
  expires_at: string;
}

export interface PendingInvitation {
  id: string;
  email: string;
  role: Role;
  workspace_id?: string | null;
  workspace_name?: string | null;
  expires_at?: string;
  created_at?: string;
}

export interface FirmOps {
  queued: number;
  running: number;
  failed: number;
  dead: number;
  oldest_queued_age_seconds: number | null;
  avg_processing_seconds_24h: number | null;
  documents_ready: number;
}

export interface DocumentCounts {
  total: number;
  ready: number;
  processing: number;
  queued: number;
  failed: number;
}

export interface Workspace {
  id: string;
  name: string;
  slug: string;
  created_at: string;
  document_counts?: DocumentCounts;
}

export interface WorkspaceLimits {
  max_pdfs_per_workspace?: number;
  max_upload_bytes?: number;
  max_files_per_batch?: number;
  max_pdf_pages?: number;
  pdf_count?: number;
  [k: string]: unknown;
}

export interface WorkspaceDetail extends Workspace {
  members: { user_id: string; full_name: string; role: Role }[];
  limits?: WorkspaceLimits;
}

export type DocStatus = "queued" | "processing" | "ready" | "failed";

export interface DocumentSummary {
  id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  page_count: number | null;
  status: DocStatus;
  stage: string | null;
  failed_stage: "extraction" | "indexing" | null;
  error_code: string | null;
  error_message: string | null;
  doc_type: string | null;
  content_sha256: string;
  created_at: string;
  updated_at: string;
  ready_at: string | null;
  attempts: { extract: number; index: number };
  warnings_count: number;
}

export interface DocumentEvent {
  event: string;
  stage: string | null;
  message: string | null;
  attempt: number | null;
  created_at: string;
}

export interface DocumentDetail extends DocumentSummary {
  events: DocumentEvent[];
}

export interface UploadItem {
  filename: string;
  outcome: "accepted" | "duplicate" | "rejected";
  document_id?: string;
  status?: string;
  error?: { code: string; message: string };
}

export interface UploadResult {
  batch_id: string;
  items: UploadItem[];
}

export interface PageInfo {
  page_no: number;
  width: number;
  height: number;
  rotation: number;
  source: string;
  ocr_confidence: number | null;
  transcription: string | null;
  /** null when no rendered image exists for the page. */
  image_url: string | null;
}

export type BBox = [number, number, number, number];

export interface Source {
  document_id: string;
  page: number;
  bbox: BBox | null;
  anchor: string | null;
}

export type FieldStatus = "present" | "missing" | "illegible" | "ambiguous";

export interface Field<T = unknown> {
  value: T | null;
  raw: string | null;
  status: FieldStatus;
  confidence: number;
  source: Source | null;
}

export interface ExtractionWarning {
  code: string;
  severity: "info" | "warning" | "review";
  message: string;
  source: Source | null;
}

export interface LineItem {
  row: number;
  sku?: Field<string>;
  description?: Field<string>;
  hsn?: Field<string>;
  quantity?: Field<number>;
  unit?: Field<string>;
  unit_price?: Field<number>;
  tax_rate?: Field<number>;
  amount?: Field<number>;
  source: Source | null;
}

export interface Reconciliation {
  rows_sum: number | null;
  expected_total: number | null;
  displayed_total: number | null;
  difference: number | null;
  status: "match" | "mismatch" | "insufficient_data";
  checks: string[];
}

export interface InvoiceData {
  vendor?: Field<string>;
  invoice_number?: Field<string>;
  date?: Field<string>;
  currency?: Field<string>;
  bill_to?: Field<string>;
  original_invoice_ref?: Field<string>;
  is_credit_note: boolean;
  line_items: LineItem[];
  totals: {
    subtotal?: Field<number>;
    tax?: Field<number>;
    total?: Field<number>;
    other_charges?: { label: string; amount: Field<number> }[];
  };
  reconciliation: Reconciliation | null;
}

export interface Party {
  role: string;
  name: Field<string>;
  gstin: Field<string>;
  attributes?: Record<string, unknown>;
}

export interface TableData {
  page: number;
  bbox: BBox | null;
  title: string | null;
  header: string[];
  rows: { cells: (string | null)[]; source: Source | null }[];
  continued_from_previous_page: boolean;
}

export interface Handwriting {
  text: string | null;
  legible: boolean;
  confidence: number;
  source: Source | null;
}

export interface DocumentData {
  doc_type: string;
  title?: Field<string>;
  invoice: InvoiceData | null;
  parties: Party[];
  tables: TableData[];
  handwriting: Handwriting[];
  sections: { heading: string; page: number; source: Source | null }[];
}

export interface ExtractionExport {
  schema_version: string;
  document: {
    id: string;
    filename: string;
    workspace_id: string;
    mime_type: string;
    page_count: number | null;
    status: string;
    doc_type: string | null;
    content_sha256: string;
  };
  extractor_version: string;
  pages: Omit<PageInfo, "image_url">[];
  data: DocumentData;
  warnings: ExtractionWarning[];
}

export interface ChatSession {
  id: string;
  title: string | null;
  created_at: string;
  updated_at: string;
}

export interface Citation {
  n: number;
  document_id: string;
  filename: string;
  page_no: number;
  chunk_id: string;
  kind: string;
  section_path: string | null;
  quote: string;
  context: string | null;
  bbox: BBox | null;
}

export interface AnswerFact {
  role: string;
  name: string | null;
  gstin: string | null;
  document_id: string;
  filename: string;
  page_no: number;
  bbox: BBox | null;
  citation_n: number | null;
}

export interface Answer {
  answer: string;
  status: "answered" | "partial" | "not_found";
  citations: Citation[];
  facts: AnswerFact[];
  conflicts: { summary: string; citation_ns: number[] }[];
  unanswered: string[];
  meta: {
    cache: "hit" | "miss" | "bypass";
    cache_key: string;
    index_version: number;
    model: string;
    retrieval_ms: number;
    total_ms: number;
    scope: "workspace" | "document";
    document_id: string | null;
  };
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  answer: Answer | null;
  created_at: string;
}

export interface Passage {
  chunk_id: string;
  document_id: string;
  filename: string;
  page_no: number;
  kind: string;
  section_path: string | null;
  text: string;
  context: string | null;
  bbox: BBox | null;
  score: number;
}
