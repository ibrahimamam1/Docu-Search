import { useAuthStore } from "../stores/authStore";
import type {
  ChatDonePayload,
  ChatErrorPayload,
  ChatMessage,
  ChatSession,
  ChatSourcesPayload,
  DocumentItem,
  DocumentStatusEvent,
  PresignedViewResponse,
  SearchMode,
  SearchResponse,
  TokenResponse,
  UploadInitResponse,
  User,
  Workspace,
} from "../types/api";
import { readSseStream } from "./sse";

function normalizeApiBase(raw: string | undefined): string {
  const base = (raw || "/api/v1").trim().replace(/\/+$/, "");
  return base.endsWith("/api/v1") ? base : `${base}/api/v1`;
}

const API_BASE = normalizeApiBase(import.meta.env.VITE_API_BASE_URL);

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

let refreshInFlight: Promise<string | null> | null = null;

export async function refreshAccessToken(): Promise<string | null> {
  if (refreshInFlight) return refreshInFlight;

  refreshInFlight = (async () => {
    try {
      const resp = await fetch(`${API_BASE}/auth/refresh`, {
        method: "POST",
        credentials: "include",
      });
      if (!resp.ok) {
        useAuthStore.getState().clearSession();
        return null;
      }
      const data = (await resp.json()) as TokenResponse;
      useAuthStore.getState().setSession(data.access_token, data.user);
      return data.access_token;
    } catch {
      useAuthStore.getState().clearSession();
      return null;
    } finally {
      refreshInFlight = null;
    }
  })();

  return refreshInFlight;
}

export async function apiFetch(
  path: string,
  init: RequestInit = {},
  retryOn401 = true,
): Promise<Response> {
  const token = useAuthStore.getState().accessToken;
  const headers = new Headers(init.headers);
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (init.body && typeof init.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const resp = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
    credentials: "include",
  });

  if (resp.status === 401 && retryOn401) {
    const newToken = await refreshAccessToken();
    if (newToken) {
      headers.set("Authorization", `Bearer ${newToken}`);
      return fetch(`${API_BASE}${path}`, {
        ...init,
        headers,
        credentials: "include",
      });
    }
  }
  return resp;
}

async function apiJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const resp = await apiFetch(path, init);
  if (!resp.ok) {
    let detail = `Request failed (${resp.status})`;
    try {
      const errBody = await resp.json();
      if (typeof errBody?.detail === "string") detail = errBody.detail;
    } catch {
      // ignore non-JSON error body
    }
    throw new ApiError(resp.status, detail);
  }
  if (resp.status === 204) {
    return undefined as T;
  }
  return (await resp.json()) as T;
}

// --- Auth ---
export const authApi = {
  register: (email: string, password: string, full_name: string) =>
    apiJson<TokenResponse>("/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, password, full_name }),
    }),
  login: (email: string, password: string) =>
    apiJson<TokenResponse>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  demoLogin: () => apiJson<TokenResponse>("/auth/demo", { method: "POST" }),
  logout: () => apiJson<void>("/auth/logout", { method: "POST" }),
  me: () => apiJson<User>("/auth/me"),
};

// --- Workspaces ---
export const workspacesApi = {
  list: () => apiJson<Workspace[]>("/workspaces"),
  create: (name: string) =>
    apiJson<Workspace>("/workspaces", {
      method: "POST",
      body: JSON.stringify({ name }),
    }),
};

// --- Documents ---
export const documentsApi = {
  list: (workspaceId: string) =>
    apiJson<DocumentItem[]>(`/workspaces/${workspaceId}/documents`),
  uploadInit: (
    workspaceId: string,
    payload: {
      filename: string;
      mime_type: string;
      file_size: number;
      sha256: string;
    },
  ) =>
    apiJson<UploadInitResponse>(`/workspaces/${workspaceId}/documents/upload-init`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  uploadComplete: (workspaceId: string, documentId: string) =>
    apiJson<DocumentItem>(
      `/workspaces/${workspaceId}/documents/${documentId}/upload-complete`,
      { method: "POST" },
    ),
  retry: (workspaceId: string, documentId: string) =>
    apiJson<DocumentItem>(
      `/workspaces/${workspaceId}/documents/${documentId}/retry`,
      { method: "POST" },
    ),
  getViewUrl: (workspaceId: string, documentId: string) =>
    apiJson<PresignedViewResponse>(
      `/workspaces/${workspaceId}/documents/${documentId}/view-url`,
    ),
  remove: (workspaceId: string, documentId: string) =>
    apiJson<void>(`/workspaces/${workspaceId}/documents/${documentId}`, {
      method: "DELETE",
    }),
  subscribeEvents: async (
    workspaceId: string,
    onEvent: (ev: DocumentStatusEvent) => void,
    signal: AbortSignal,
  ) => {
    const resp = await apiFetch(`/workspaces/${workspaceId}/documents/events`, {
      method: "GET",
      signal,
    });
    if (!resp.ok || !resp.body) {
      throw new ApiError(resp.status, "Unable to open document events stream");
    }
    await readSseStream(
      resp.body,
      (frame) => {
        if (frame.event === "document_status") {
          onEvent(JSON.parse(frame.data) as DocumentStatusEvent);
        }
      },
      signal,
    );
  },
};

// --- Hybrid Search & Grounded QA ---
export const searchApi = {
  hybridPreview: (
    workspaceId: string,
    payload: {
      query: string;
      document_ids?: string[] | null;
      top_k?: number;
      mode?: SearchMode;
    },
  ) =>
    apiJson<SearchResponse>(`/workspaces/${workspaceId}/search`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};

export const chatApi = {
  listSessions: (workspaceId: string) =>
    apiJson<ChatSession[]>(`/workspaces/${workspaceId}/chat/sessions`),
  listMessages: (workspaceId: string, sessionId: string) =>
    apiJson<ChatMessage[]>(
      `/workspaces/${workspaceId}/chat/sessions/${sessionId}/messages`,
    ),
  deleteSession: (workspaceId: string, sessionId: string) =>
    apiJson<void>(`/workspaces/${workspaceId}/chat/sessions/${sessionId}`, {
      method: "DELETE",
    }),
  submitFeedback: (
    workspaceId: string,
    messageId: string,
    payload: { feedback: number; citation_accurate?: boolean },
  ) =>
    apiJson<ChatMessage>(
      `/workspaces/${workspaceId}/chat/messages/${messageId}/feedback`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),
  streamQa: async (
    workspaceId: string,
    payload: {
      query: string;
      session_id?: string | null;
      document_ids?: string[] | null;
      top_k?: number;
    },
    handlers: {
      onSources: (data: ChatSourcesPayload) => void;
      onToken: (delta: string) => void;
      onDone: (data: ChatDonePayload) => void;
      onError: (data: ChatErrorPayload) => void;
    },
    signal: AbortSignal,
  ) => {
    const resp = await apiFetch(`/workspaces/${workspaceId}/chat/stream`, {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    });
    if (!resp.ok || !resp.body) {
      let detail = `Stream request failed (${resp.status})`;
      try {
        const err = await resp.json();
        if (typeof err?.detail === "string") detail = err.detail;
      } catch {
        // ignore
      }
      throw new ApiError(resp.status, detail);
    }

    await readSseStream(
      resp.body,
      (frame) => {
        const parsed = JSON.parse(frame.data);
        if (frame.event === "sources") {
          handlers.onSources(parsed as ChatSourcesPayload);
        } else if (frame.event === "token") {
          handlers.onToken(String(parsed.delta ?? ""));
        } else if (frame.event === "done") {
          handlers.onDone(parsed as ChatDonePayload);
        } else if (frame.event === "error") {
          handlers.onError(parsed as ChatErrorPayload);
        }
      },
      signal,
    );
  },
};
