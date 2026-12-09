export type WorkspaceRole = "owner" | "editor" | "viewer";

export interface User {
  id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  created_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  user: User;
}

export interface Workspace {
  id: string;
  name: string;
  created_by: string | null;
  created_at: string;
  role: WorkspaceRole;
}

export type DocumentStatus =
  | "pending"
  | "queued"
  | "parsing"
  | "embedding"
  | "ready"
  | "failed";

export interface DocumentItem {
  id: string;
  workspace_id: string;
  uploaded_by: string | null;
  filename: string;
  mime_type: string;
  file_size: number;
  sha256: string;
  page_count: number | null;
  status: DocumentStatus;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface UploadInitResponse {
  duplicate: boolean;
  document: DocumentItem;
  upload_url: string | null;
  upload_headers: Record<string, string>;
}

export interface PresignedViewResponse {
  url: string;
  expires_in: number;
}

export interface DocumentStatusEvent {
  document_id: string;
  workspace_id: string;
  status: DocumentStatus;
  page_count: number | null;
  chunk_count: number | null;
  error_message: string | null;
  timestamp: string;
}

export interface BBoxItem {
  page: number;
  x: number;
  y: number;
  w: number;
  h: number;
}

export type SearchMode = "hybrid" | "vector" | "lexical";

export interface SearchResultItem {
  chunk_id: string;
  document_id: string;
  filename: string;
  page_number: number;
  section_heading: string | null;
  raw_text: string;
  bboxes: BBoxItem[];
  dense_score: number | null;
  sparse_score: number | null;
  rrf_score: number;
}

export interface SearchResponse {
  query: string;
  mode: SearchMode;
  latency_ms: number;
  results: SearchResultItem[];
}

export interface ChatSession {
  id: string;
  workspace_id: string;
  user_id: string | null;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface Citation {
  citation_index: number;
  chunk_id: string | null;
  document_id: string;
  filename: string;
  page_number: number;
  section_heading: string | null;
  excerpt: string;
  bboxes: BBoxItem[];
}

export interface ChatMessage {
  id: string;
  session_id: string;
  role: "user" | "assistant";
  content: string;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  ttft_ms: number | null;
  latency_ms: number | null;
  feedback: number | null;
  citation_accurate: boolean | null;
  created_at: string;
  citations: Citation[];
}

export interface ChatSourcesPayload {
  session_id: string;
  citations: Citation[];
}

export interface ChatDonePayload {
  session_id: string;
  message_id: string;
  ttft_ms: number | null;
  latency_ms: number;
  prompt_tokens: number | null;
  completion_tokens: number | null;
}

export interface ChatErrorPayload {
  message: string;
  partial_content?: string;
}
