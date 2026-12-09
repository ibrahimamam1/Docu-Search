import { AlertCircle, CheckCircle2, FileText, Loader2, RotateCw, Trash2 } from "lucide-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { documentsApi } from "../api/client";
import { useViewerStore } from "../stores/viewerStore";
import type { DocumentItem, DocumentStatus } from "../types/api";

const STATUS_META: Record<
  DocumentStatus,
  { label: string; color: string; bg: string; spinning?: boolean }
> = {
  pending: { label: "Uploading", color: "#cbd5e1", bg: "rgba(148,163,184,0.16)" },
  queued: { label: "Queued", color: "#93c5fd", bg: "rgba(59,130,246,0.16)", spinning: true },
  parsing: { label: "Parsing", color: "#fcd34d", bg: "rgba(245,158,11,0.16)", spinning: true },
  embedding: { label: "Indexing", color: "#c4b5fd", bg: "rgba(139,92,246,0.16)", spinning: true },
  ready: { label: "Ready", color: "#6ee7b7", bg: "rgba(16,185,129,0.16)" },
  failed: { label: "Failed", color: "#fca5a5", bg: "rgba(239,68,68,0.18)" },
};

export function DocumentList({
  workspaceId,
  documents,
  canEdit,
}: {
  workspaceId: string;
  documents: DocumentItem[];
  canEdit: boolean;
}) {
  const queryClient = useQueryClient();
  const activeDocumentId = useViewerStore((s) => s.activeDocumentId);
  const openDocument = useViewerStore((s) => s.openDocument);

  const retryMutation = useMutation({
    mutationFn: (docId: string) => documentsApi.retry(workspaceId, docId),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ["documents", workspaceId] }),
  });

  const deleteMutation = useMutation({
    mutationFn: (docId: string) => documentsApi.remove(workspaceId, docId),
    onSuccess: (_data, docId) => {
      if (activeDocumentId === docId) {
        useViewerStore.setState({ activeDocumentId: null, highlightBBoxes: [] });
      }
      void queryClient.invalidateQueries({ queryKey: ["documents", workspaceId] });
    },
  });

  if (documents.length === 0) {
    return (
      <div style={{ padding: "0.75rem", fontSize: "0.82rem", color: "var(--text-secondary)" }}>
        No documents yet. Upload a PDF or Markdown file above to start indexing.
      </div>
    );
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 4, padding: "0.5rem" }}>
      {documents.map((doc) => {
        const meta = STATUS_META[doc.status];
        const selected = doc.id === activeDocumentId;
        return (
          <div
            key={doc.id}
            onClick={() => openDocument(doc.id, 1)}
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 8,
              padding: "0.45rem 0.6rem",
              borderRadius: 6,
              cursor: "pointer",
              background: selected ? "var(--bg-tertiary)" : "transparent",
              border: `1px solid ${selected ? "#3b82f6" : "transparent"}`,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
              <FileText size={15} color={selected ? "#93c5fd" : "#94a3b8"} />
              <div style={{ minWidth: 0 }}>
                <div
                  title={doc.filename}
                  style={{
                    fontSize: "0.84rem",
                    whiteSpace: "nowrap",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    maxWidth: 190,
                  }}
                >
                  {doc.filename}
                </div>
                <div style={{ fontSize: "0.72rem", color: "var(--text-secondary)" }}>
                  {(doc.file_size / 1024).toFixed(1)} KB
                  {doc.page_count ? ` • ${doc.page_count}p` : ""}
                </div>
              </div>
            </div>

            <div style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0 }}>
              <span
                title={doc.error_message ?? meta.label}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 4,
                  fontSize: "0.72rem",
                  padding: "0.15rem 0.45rem",
                  borderRadius: 999,
                  color: meta.color,
                  background: meta.bg,
                }}
              >
                {meta.spinning && <Loader2 size={11} />}
                {doc.status === "ready" && <CheckCircle2 size={11} />}
                {doc.status === "failed" && <AlertCircle size={11} />}
                {meta.label}
              </span>

              {canEdit && doc.status === "failed" && (
                <button
                  type="button"
                  title="Retry ingestion"
                  onClick={(e) => {
                    e.stopPropagation();
                    retryMutation.mutate(doc.id);
                  }}
                  style={iconBtnStyle}
                >
                  <RotateCw size={13} color="#93c5fd" />
                </button>
              )}

              {canEdit && (
                <button
                  type="button"
                  title="Delete document"
                  onClick={(e) => {
                    e.stopPropagation();
                    deleteMutation.mutate(doc.id);
                  }}
                  style={iconBtnStyle}
                >
                  <Trash2 size={13} color="#94a3b8" />
                </button>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}

const iconBtnStyle = {
  background: "transparent",
  border: "none",
  padding: 4,
  display: "inline-flex",
  alignItems: "center",
  justifyContent: "center",
  borderRadius: 4,
} as const;
