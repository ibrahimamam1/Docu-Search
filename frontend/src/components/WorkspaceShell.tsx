import { useEffect, useState } from "react";
import { FileSearch, LogOut, Plus } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { authApi, documentsApi, workspacesApi } from "../api/client";
import { useAuthStore } from "../stores/authStore";
import { useViewerStore } from "../stores/viewerStore";
import type { DocumentItem } from "../types/api";
import { ChatPanel } from "./ChatPanel";
import { DocumentList } from "./DocumentList";
import { DocumentViewer } from "./DocumentViewer";
import { UploadDropzone } from "./UploadDropzone";

export function WorkspaceShell() {
  const queryClient = useQueryClient();
  const user = useAuthStore((s) => s.user);
  const clearSession = useAuthStore((s) => s.clearSession);

  const activeWorkspaceId = useViewerStore((s) => s.activeWorkspaceId);
  const setWorkspace = useViewerStore((s) => s.setWorkspace);
  const activeDocumentId = useViewerStore((s) => s.activeDocumentId);

  const [leftPct, setLeftPct] = useState(50);
  const [creatingWs, setCreatingWs] = useState(false);
  const [newWsName, setNewWsName] = useState("");

  const workspacesQuery = useQuery({
    queryKey: ["workspaces"],
    queryFn: workspacesApi.list,
  });

  useEffect(() => {
    const first = workspacesQuery.data?.[0];
    if (first && !activeWorkspaceId) {
      setWorkspace(first.id);
    }
  }, [workspacesQuery.data, activeWorkspaceId, setWorkspace]);

  const activeWorkspace = workspacesQuery.data?.find((w) => w.id === activeWorkspaceId) ?? null;
  const canEdit = activeWorkspace?.role === "owner" || activeWorkspace?.role === "editor";

  const documentsQuery = useQuery({
    queryKey: ["documents", activeWorkspaceId],
    queryFn: () => documentsApi.list(activeWorkspaceId!),
    enabled: Boolean(activeWorkspaceId),
  });

  // Subscribe to workspace SSE document ingestion status stream
  useEffect(() => {
    if (!activeWorkspaceId) return;
    const controller = new AbortController();

    const run = async () => {
      try {
        await documentsApi.subscribeEvents(
          activeWorkspaceId,
          (ev) => {
            queryClient.setQueryData<DocumentItem[]>(
              ["documents", activeWorkspaceId],
              (prev) =>
                prev?.map((doc) =>
                  doc.id === ev.document_id
                    ? {
                        ...doc,
                        status: ev.status,
                        page_count: ev.page_count ?? doc.page_count,
                        error_message: ev.error_message,
                      }
                    : doc,
                ),
            );
          },
          controller.signal,
        );
      } catch {
        // Ignore abort / transient disconnect; query polling/refetch keeps state synced
      }
    };
    void run();

    return () => controller.abort();
  }, [activeWorkspaceId, queryClient]);

  const createWorkspaceMutation = useMutation({
    mutationFn: (name: string) => workspacesApi.create(name),
    onSuccess: (created) => {
      setCreatingWs(false);
      setNewWsName("");
      void queryClient.invalidateQueries({ queryKey: ["workspaces"] });
      setWorkspace(created.id);
    },
  });

  const handleLogout = async () => {
    await authApi.logout().catch(() => undefined);
    clearSession();
    queryClient.clear();
  };

  const documents = documentsQuery.data ?? [];
  const activeDocument = documents.find((d) => d.id === activeDocumentId) ?? null;

  const startResize = () => {
    const onMove = (ev: MouseEvent) => {
      const pct = (ev.clientX / window.innerWidth) * 100;
      setLeftPct(Math.max(28, Math.min(72, pct)));
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%" }}>
      {/* Top Bar */}
      <header
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          padding: "0.55rem 1rem",
          borderBottom: "1px solid var(--border-subtle)",
          background: "var(--bg-secondary)",
          gap: 12,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <FileSearch size={20} color="#3b82f6" />
          <span style={{ fontWeight: 700, fontSize: "0.95rem" }}>DocuSearch</span>

          <select
            aria-label="Active workspace"
            value={activeWorkspaceId ?? ""}
            onChange={(e) => setWorkspace(e.target.value)}
            style={{
              padding: "0.3rem 0.6rem",
              borderRadius: 6,
              border: "1px solid var(--border-subtle)",
              background: "var(--bg-primary)",
              color: "var(--text-primary)",
              fontSize: "0.85rem",
            }}
          >
            {workspacesQuery.data?.map((ws) => (
              <option key={ws.id} value={ws.id}>
                {ws.name} ({ws.role})
              </option>
            ))}
          </select>

          {creatingWs ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (newWsName.trim()) createWorkspaceMutation.mutate(newWsName.trim());
              }}
              style={{ display: "flex", gap: 4 }}
            >
              <input
                autoFocus
                placeholder="Workspace name"
                value={newWsName}
                onChange={(e) => setNewWsName(e.target.value)}
                style={{
                  padding: "0.25rem 0.5rem",
                  borderRadius: 6,
                  border: "1px solid var(--border-subtle)",
                  background: "var(--bg-primary)",
                  color: "var(--text-primary)",
                  fontSize: "0.82rem",
                }}
              />
              <button type="submit" style={headerBtnStyle}>
                Save
              </button>
              <button
                type="button"
                onClick={() => setCreatingWs(false)}
                style={headerBtnStyle}
              >
                Cancel
              </button>
            </form>
          ) : (
            <button
              type="button"
              onClick={() => setCreatingWs(true)}
              style={headerBtnStyle}
            >
              <Plus size={13} /> Workspace
            </button>
          )}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <span style={{ fontSize: "0.82rem", color: "var(--text-secondary)" }}>
            {user?.full_name} ({user?.email})
          </span>
          <button type="button" onClick={() => void handleLogout()} style={headerBtnStyle}>
            <LogOut size={13} /> Sign out
          </button>
        </div>
      </header>

      {/* Resizable Two-Pane Split Screen */}
      <div style={{ display: "flex", flex: 1, minHeight: 0 }}>
        {/* Left Pane: Upload + File Library + Document Viewer */}
        <section
          style={{
            width: `${leftPct}%`,
            display: "flex",
            flexDirection: "column",
            minWidth: 0,
            minHeight: 0,
            background: "var(--bg-secondary)",
          }}
        >
          {activeWorkspaceId && (
            <>
              <UploadDropzone workspaceId={activeWorkspaceId} disabled={!canEdit} />
              <div
                style={{
                  maxHeight: 200,
                  overflowY: "auto",
                  borderBottom: "1px solid var(--border-subtle)",
                }}
              >
                <DocumentList
                  workspaceId={activeWorkspaceId}
                  documents={documents}
                  canEdit={Boolean(canEdit)}
                />
              </div>
              <DocumentViewer workspaceId={activeWorkspaceId} document={activeDocument} />
            </>
          )}
        </section>

        {/* Drag Divider */}
        <div
          role="separator"
          aria-orientation="vertical"
          onMouseDown={startResize}
          style={{
            width: 5,
            cursor: "col-resize",
            background: "var(--border-subtle)",
            flexShrink: 0,
          }}
        />

        {/* Right Pane: Grounded QA & Hybrid Search */}
        <section
          style={{
            flex: 1,
            display: "flex",
            flexDirection: "column",
            minWidth: 0,
            minHeight: 0,
            background: "var(--bg-primary)",
          }}
        >
          {activeWorkspaceId && (
            <ChatPanel workspaceId={activeWorkspaceId} documents={documents} />
          )}
        </section>
      </div>
    </div>
  );
}

const headerBtnStyle = {
  display: "inline-flex",
  alignItems: "center",
  gap: 5,
  padding: "0.3rem 0.6rem",
  borderRadius: 6,
  border: "1px solid var(--border-subtle)",
  background: "var(--bg-tertiary)",
  color: "var(--text-primary)",
  fontSize: "0.8rem",
} as const;
