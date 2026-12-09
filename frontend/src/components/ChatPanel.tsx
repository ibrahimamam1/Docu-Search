import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import {
  Check,
  MessageSquarePlus,
  Search,
  Send,
  Square,
  ThumbsDown,
  ThumbsUp,
} from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ApiError, chatApi, searchApi } from "../api/client";
import { useViewerStore } from "../stores/viewerStore";
import type {
  ChatMessage,
  Citation,
  DocumentItem,
  SearchMode,
  SearchResultItem,
} from "../types/api";

function CitedText({
  text,
  citations,
  onCitationClick,
}: {
  text: string;
  citations: Citation[];
  onCitationClick: (citation: Citation) => void;
}) {
  const citationMap = new Map(citations.map((c) => [c.citation_index, c]));

  const renderInlineCitations = (raw: string): ReactNode[] => {
    const parts = raw.split(/(\[\d+\])/g);
    return parts.map((part, idx) => {
      const match = /^\[(\d+)\]$/.exec(part);
      if (!match) return part;
      const citeIndex = Number(match[1]);
      const citation = citationMap.get(citeIndex);
      if (!citation) return part;
      return (
        <button
          key={`${citeIndex}-${idx}`}
          type="button"
          onClick={() => onCitationClick(citation)}
          title={`${citation.filename} (Page ${citation.page_number})`}
          style={{
            display: "inline-flex",
            alignItems: "center",
            padding: "0.05rem 0.38rem",
            margin: "0 0.15rem",
            borderRadius: 999,
            border: "1px solid rgba(245, 158, 11, 0.55)",
            background: "rgba(245, 158, 11, 0.18)",
            color: "#fcd34d",
            fontSize: "0.75rem",
            fontWeight: 600,
            verticalAlign: "baseline",
          }}
        >
          [{citeIndex}]
        </button>
      );
    });
  };

  return (
    <div className="markdown-body">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          p: ({ children }) => <p>{processChildren(children, renderInlineCitations)}</p>,
          li: ({ children }) => <li>{processChildren(children, renderInlineCitations)}</li>,
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}

function processChildren(
  children: ReactNode,
  transform: (s: string) => ReactNode[],
): ReactNode {
  if (typeof children === "string") {
    return transform(children);
  }
  if (Array.isArray(children)) {
    return children.map((child, idx) =>
      typeof child === "string" ? <span key={idx}>{transform(child)}</span> : child,
    );
  }
  return children;
}

export function ChatPanel({
  workspaceId,
  documents,
}: {
  workspaceId: string;
  documents: DocumentItem[];
}) {
  const queryClient = useQueryClient();
  const activeSessionId = useViewerStore((s) => s.activeSessionId);
  const setSessionId = useViewerStore((s) => s.setSessionId);
  const activeDocumentId = useViewerStore((s) => s.activeDocumentId);
  const scopeMode = useViewerStore((s) => s.scopeMode);
  const setScopeMode = useViewerStore((s) => s.setScopeMode);
  const jumpToCitation = useViewerStore((s) => s.jumpToCitation);

  const [tab, setTab] = useState<"qa" | "search">("qa");
  const [input, setInput] = useState("");
  const [searchMode, setSearchMode] = useState<SearchMode>("hybrid");
  const [searchResults, setSearchResults] = useState<{
    latency_ms: number;
    results: SearchResultItem[];
  } | null>(null);

  const [streaming, setStreaming] = useState(false);
  const [pendingUserMsg, setPendingUserMsg] = useState<string | null>(null);
  const [streamingText, setStreamingText] = useState("");
  const [streamingCitations, setStreamingCitations] = useState<Citation[]>([]);
  const [streamError, setStreamError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, [workspaceId]);

  const readyDocs = documents.filter((d) => d.status === "ready");
  const scopedDocIds =
    scopeMode === "active" && activeDocumentId ? [activeDocumentId] : null;

  const sessionsQuery = useQuery({
    queryKey: ["chat-sessions", workspaceId],
    queryFn: () => chatApi.listSessions(workspaceId),
  });

  const messagesQuery = useQuery({
    queryKey: ["chat-messages", workspaceId, activeSessionId],
    queryFn: () => chatApi.listMessages(workspaceId, activeSessionId!),
    enabled: Boolean(activeSessionId),
  });

  const feedbackMutation = useMutation({
    mutationFn: (vars: {
      messageId: string;
      feedback: number;
      citation_accurate?: boolean;
    }) =>
      chatApi.submitFeedback(workspaceId, vars.messageId, {
        feedback: vars.feedback,
        citation_accurate: vars.citation_accurate,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["chat-messages", workspaceId, activeSessionId],
      });
    },
  });

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const query = input.trim();
    if (!query || streaming) return;
    setStreamError(null);

    if (tab === "search") {
      try {
        const res = await searchApi.hybridPreview(workspaceId, {
          query,
          document_ids: scopedDocIds,
          mode: searchMode,
          top_k: 8,
        });
        setSearchResults({ latency_ms: res.latency_ms, results: res.results });
      } catch (err) {
        setStreamError(err instanceof ApiError ? err.message : "Search failed");
      }
      return;
    }

    setInput("");
    setPendingUserMsg(query);
    setStreamingText("");
    setStreamingCitations([]);
    setStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;
    let resolvedSessionId = activeSessionId;

    try {
      await chatApi.streamQa(
        workspaceId,
        {
          query,
          session_id: activeSessionId,
          document_ids: scopedDocIds,
          top_k: 6,
        },
        {
          onSources: (data) => {
            resolvedSessionId = data.session_id;
            setSessionId(data.session_id);
            setStreamingCitations(data.citations);
          },
          onToken: (delta) => {
            setStreamingText((prev) => prev + delta);
          },
          onDone: (data) => {
            resolvedSessionId = data.session_id;
            setSessionId(data.session_id);
          },
          onError: (data) => {
            setStreamError(data.message);
          },
        },
        controller.signal,
      );
    } catch (err) {
      if (!(err instanceof DOMException && err.name === "AbortError")) {
        setStreamError(err instanceof Error ? err.message : "Stream failed");
      }
    } finally {
      setStreaming(false);
      setPendingUserMsg(null);
      setStreamingText("");
      setStreamingCitations([]);
      if (resolvedSessionId) {
        await queryClient.invalidateQueries({
          queryKey: ["chat-messages", workspaceId, resolvedSessionId],
        });
      }
      await queryClient.invalidateQueries({ queryKey: ["chat-sessions", workspaceId] });
    }
  };

  const messages: ChatMessage[] = messagesQuery.data ?? [];

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", minHeight: 0 }}>
      {/* Top Controls */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          padding: "0.55rem 0.75rem",
          borderBottom: "1px solid var(--border-subtle)",
          background: "var(--bg-secondary)",
          gap: 8,
          flexWrap: "wrap",
        }}
      >
        <div style={{ display: "flex", gap: 6 }}>
          <button
            type="button"
            onClick={() => setTab("qa")}
            style={tabBtnStyle(tab === "qa")}
          >
            Grounded QA
          </button>
          <button
            type="button"
            onClick={() => setTab("search")}
            style={tabBtnStyle(tab === "search")}
          >
            <Search size={13} /> Hybrid Preview
          </button>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <select
            aria-label="Search scope"
            value={scopeMode}
            onChange={(e) => setScopeMode(e.target.value as "all" | "active")}
            style={selectStyle}
          >
            <option value="all">Search all {readyDocs.length} ready docs</option>
            <option value="active" disabled={!activeDocumentId}>
              Search current file only
            </option>
          </select>

          {tab === "qa" && (
            <button
              type="button"
              title="New conversation"
              onClick={() => setSessionId(null)}
              style={{
                ...selectStyle,
                display: "inline-flex",
                alignItems: "center",
                gap: 4,
              }}
            >
              <MessageSquarePlus size={14} /> New
            </button>
          )}
        </div>
      </div>

      {/* Session Picker for QA */}
      {tab === "qa" && (sessionsQuery.data?.length ?? 0) > 0 && (
        <div
          style={{
            display: "flex",
            gap: 6,
            padding: "0.4rem 0.75rem",
            overflowX: "auto",
            borderBottom: "1px solid var(--border-subtle)",
            background: "var(--bg-primary)",
          }}
        >
          {sessionsQuery.data!.slice(0, 6).map((sess) => (
            <button
              key={sess.id}
              type="button"
              onClick={() => setSessionId(sess.id)}
              style={{
                fontSize: "0.75rem",
                padding: "0.2rem 0.55rem",
                borderRadius: 999,
                border: `1px solid ${
                  sess.id === activeSessionId ? "#3b82f6" : "var(--border-subtle)"
                }`,
                background:
                  sess.id === activeSessionId ? "rgba(59,130,246,0.18)" : "var(--bg-secondary)",
                color: "var(--text-primary)",
                whiteSpace: "nowrap",
              }}
            >
              {sess.title}
            </button>
          ))}
        </div>
      )}

      {/* Main Scroll Area */}
      <div style={{ flex: 1, overflow: "auto", padding: "1rem", display: "grid", gap: 12, alignContent: "start" }}>
        {tab === "qa" ? (
          <>
            {messages.length === 0 && !pendingUserMsg && (
              <div style={{ color: "var(--text-secondary)", fontSize: "0.9rem" }}>
                Ask any question across your workspace documents. Answers stream with clickable{" "}
                <code>[1]</code> citations linked to exact PDF pages and highlights.
              </div>
            )}

            {messages.map((msg) => (
              <div
                key={msg.id}
                style={{
                  padding: "0.75rem 0.9rem",
                  borderRadius: 10,
                  background:
                    msg.role === "user" ? "rgba(59, 130, 246, 0.14)" : "var(--bg-secondary)",
                  border: "1px solid var(--border-subtle)",
                }}
              >
                <div style={{ fontSize: "0.72rem", color: "var(--text-secondary)", marginBottom: 4 }}>
                  {msg.role === "user" ? "You" : "Assistant"}
                  {msg.latency_ms != null && ` • ${msg.latency_ms} ms`}
                </div>

                {msg.role === "user" ? (
                  <div style={{ fontSize: "0.92rem" }}>{msg.content}</div>
                ) : (
                  <>
                    <CitedText
                      text={msg.content}
                      citations={msg.citations}
                      onCitationClick={jumpToCitation}
                    />
                    {msg.citations.length > 0 && (
                      <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 8 }}>
                        {msg.citations.map((c) => (
                          <button
                            key={c.citation_index}
                            type="button"
                            onClick={() => jumpToCitation(c)}
                            style={sourceChipStyle}
                          >
                            [{c.citation_index}] {c.filename} p.{c.page_number}
                          </button>
                        ))}
                      </div>
                    )}
                    <div style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 8 }}>
                      <button
                        type="button"
                        aria-label="Thumbs up"
                        onClick={() =>
                          feedbackMutation.mutate({
                            messageId: msg.id,
                            feedback: msg.feedback === 1 ? 0 : 1,
                          })
                        }
                        style={fbBtnStyle(msg.feedback === 1)}
                      >
                        <ThumbsUp size={13} />
                      </button>
                      <button
                        type="button"
                        aria-label="Thumbs down"
                        onClick={() =>
                          feedbackMutation.mutate({
                            messageId: msg.id,
                            feedback: msg.feedback === -1 ? 0 : -1,
                          })
                        }
                        style={fbBtnStyle(msg.feedback === -1)}
                      >
                        <ThumbsDown size={13} />
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          feedbackMutation.mutate({
                            messageId: msg.id,
                            feedback: msg.feedback ?? 1,
                            citation_accurate: !msg.citation_accurate,
                          })
                        }
                        style={{
                          ...fbBtnStyle(Boolean(msg.citation_accurate)),
                          fontSize: "0.72rem",
                          gap: 4,
                        }}
                      >
                        <Check size={12} />
                        {msg.citation_accurate ? "Citations verified" : "Verify citations"}
                      </button>
                    </div>
                  </>
                )}
              </div>
            ))}

            {pendingUserMsg && (
              <div
                style={{
                  padding: "0.75rem 0.9rem",
                  borderRadius: 10,
                  background: "rgba(59, 130, 246, 0.14)",
                  border: "1px solid var(--border-subtle)",
                }}
              >
                <div style={{ fontSize: "0.72rem", color: "var(--text-secondary)", marginBottom: 4 }}>
                  You
                </div>
                <div style={{ fontSize: "0.92rem" }}>{pendingUserMsg}</div>
              </div>
            )}

            {streaming && (
              <div
                style={{
                  padding: "0.75rem 0.9rem",
                  borderRadius: 10,
                  background: "var(--bg-secondary)",
                  border: "1px solid #3b82f6",
                }}
              >
                <div style={{ fontSize: "0.72rem", color: "#93c5fd", marginBottom: 4 }}>
                  Assistant (streaming...)
                </div>
                <CitedText
                  text={streamingText || "Searching workspace passages..."}
                  citations={streamingCitations}
                  onCitationClick={jumpToCitation}
                />
              </div>
            )}
          </>
        ) : (
          /* Hybrid Search Preview Tab */
          <>
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <span style={{ fontSize: "0.8rem", color: "var(--text-secondary)" }}>Mode:</span>
              {(["hybrid", "vector", "lexical"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setSearchMode(m)}
                  style={tabBtnStyle(searchMode === m)}
                >
                  {m}
                </button>
              ))}
              {searchResults && (
                <span style={{ marginLeft: "auto", fontSize: "0.75rem", color: "var(--text-secondary)" }}>
                  {searchResults.results.length} hits • {searchResults.latency_ms} ms
                </span>
              )}
            </div>

            {searchResults?.results.map((hit, idx) => (
              <div
                key={hit.chunk_id}
                onClick={() =>
                  jumpToCitation({
                    document_id: hit.document_id,
                    page_number: hit.page_number,
                    bboxes: hit.bboxes,
                    excerpt: hit.raw_text.slice(0, 260),
                  })
                }
                style={{
                  padding: "0.75rem",
                  borderRadius: 8,
                  background: "var(--bg-secondary)",
                  border: "1px solid var(--border-subtle)",
                  cursor: "pointer",
                }}
              >
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    fontSize: "0.76rem",
                    color: "#93c5fd",
                    marginBottom: 4,
                  }}
                >
                  <span>
                    #{idx + 1} {hit.filename} (p.{hit.page_number})
                    {hit.section_heading ? ` • ${hit.section_heading}` : ""}
                  </span>
                  <span>RRF {hit.rrf_score.toFixed(4)}</span>
                </div>
                <div style={{ fontSize: "0.85rem", color: "var(--text-primary)", lineHeight: 1.5 }}>
                  {hit.raw_text.slice(0, 320)}
                  {hit.raw_text.length > 320 ? "..." : ""}
                </div>
              </div>
            ))}
          </>
        )}

        {streamError && (
          <div style={{ color: "#fca5a5", fontSize: "0.84rem" }}>{streamError}</div>
        )}
      </div>

      {/* Composer */}
      <form
        onSubmit={handleSubmit}
        style={{
          display: "flex",
          gap: 8,
          padding: "0.75rem",
          borderTop: "1px solid var(--border-subtle)",
          background: "var(--bg-secondary)",
        }}
      >
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={
            tab === "qa"
              ? "Ask a grounded question across your docs..."
              : "Run pure hybrid search (keywords + semantics)..."
          }
          style={{
            flex: 1,
            padding: "0.6rem 0.75rem",
            borderRadius: 8,
            border: "1px solid var(--border-subtle)",
            background: "var(--bg-primary)",
            color: "var(--text-primary)",
            fontSize: "0.9rem",
          }}
        />
        {streaming ? (
          <button
            type="button"
            onClick={() => abortRef.current?.abort()}
            style={{
              padding: "0.6rem 0.9rem",
              borderRadius: 8,
              border: "1px solid #ef4444",
              background: "rgba(239, 68, 68, 0.16)",
              color: "#fca5a5",
              display: "inline-flex",
              alignItems: "center",
              gap: 6,
              fontWeight: 600,
            }}
          >
            <Square size={14} /> Stop
          </button>
        ) : (
          <button
            type="submit"
            disabled={!input.trim()}
            style={{
              padding: "0.6rem 0.95rem",
              borderRadius: 8,
              border: "none",
              background: "var(--accent)",
              color: "white",
              display: "inline-flex",
              alignItems: "center",
              gap: 6,
              fontWeight: 600,
            }}
          >
            <Send size={14} /> {tab === "qa" ? "Ask" : "Search"}
          </button>
        )}
      </form>
    </div>
  );
}

const tabBtnStyle = (active: boolean) =>
  ({
    display: "inline-flex",
    alignItems: "center",
    gap: 5,
    padding: "0.3rem 0.65rem",
    borderRadius: 6,
    border: `1px solid ${active ? "#3b82f6" : "var(--border-subtle)"}`,
    background: active ? "rgba(59, 130, 246, 0.16)" : "transparent",
    color: active ? "#93c5fd" : "var(--text-secondary)",
    fontSize: "0.8rem",
    fontWeight: 500,
  }) as const;

const selectStyle = {
  padding: "0.3rem 0.55rem",
  borderRadius: 6,
  border: "1px solid var(--border-subtle)",
  background: "var(--bg-primary)",
  color: "var(--text-primary)",
  fontSize: "0.78rem",
} as const;

const sourceChipStyle = {
  fontSize: "0.74rem",
  padding: "0.2rem 0.5rem",
  borderRadius: 6,
  border: "1px solid var(--border-subtle)",
  background: "var(--bg-tertiary)",
  color: "#cbd5e1",
} as const;

const fbBtnStyle = (active: boolean) =>
  ({
    display: "inline-flex",
    alignItems: "center",
    padding: "0.2rem 0.45rem",
    borderRadius: 5,
    border: `1px solid ${active ? "#3b82f6" : "var(--border-subtle)"}`,
    background: active ? "rgba(59, 130, 246, 0.18)" : "transparent",
    color: active ? "#93c5fd" : "var(--text-secondary)",
  }) as const;
