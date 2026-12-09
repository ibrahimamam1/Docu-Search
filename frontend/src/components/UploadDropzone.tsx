import { useRef, useState, type DragEvent } from "react";
import { UploadCloud } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { ApiError, documentsApi } from "../api/client";

const MAX_BYTES = 50 * 1024 * 1024;
const ALLOWED_EXTENSIONS = new Set([".pdf", ".md", ".markdown", ".txt", ".docx"]);

function inferMimeType(file: File): string {
  if (file.type && file.type !== "application/octet-stream") {
    return file.type;
  }
  const lower = file.name.toLowerCase();
  if (lower.endsWith(".pdf")) return "application/pdf";
  if (lower.endsWith(".md") || lower.endsWith(".markdown")) return "text/markdown";
  if (lower.endsWith(".txt")) return "text/plain";
  if (lower.endsWith(".docx")) {
    return "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
  }
  return file.type || "application/octet-stream";
}

async function computeSha256Hex(file: File): Promise<string> {
  const buffer = await file.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

export function UploadDropzone({
  workspaceId,
  disabled,
}: {
  workspaceId: string;
  disabled?: boolean;
}) {
  const queryClient = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [progressText, setProgressText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const uploadFiles = async (files: FileList | null) => {
    if (!files || files.length === 0 || disabled) return;
    setError(null);

    for (const file of Array.from(files)) {
      const extIdx = file.name.lastIndexOf(".");
      const ext = extIdx >= 0 ? file.name.slice(extIdx).toLowerCase() : "";
      if (!ALLOWED_EXTENSIONS.has(ext)) {
        setError(`Unsupported file type (${file.name}). Use PDF, MD, TXT, or DOCX.`);
        continue;
      }
      if (file.size === 0 || file.size > MAX_BYTES) {
        setError(`${file.name} exceeds 50 MB limit or is empty.`);
        continue;
      }

      try {
        setProgressText(`Hashing ${file.name}...`);
        const sha256 = await computeSha256Hex(file);
        const mimeType = inferMimeType(file);

        const initResp = await documentsApi.uploadInit(workspaceId, {
          filename: file.name,
          mime_type: mimeType,
          file_size: file.size,
          sha256,
        });

        if (initResp.duplicate) {
          setProgressText(`${file.name} already indexed (deduplicated).`);
          await queryClient.invalidateQueries({ queryKey: ["documents", workspaceId] });
          continue;
        }

        if (initResp.upload_url) {
          setProgressText(`Uploading ${file.name} to storage...`);
          const putResp = await fetch(initResp.upload_url, {
            method: "PUT",
            headers: initResp.upload_headers,
            body: file,
          });
          if (!putResp.ok) {
            throw new Error(`Object storage upload failed (${putResp.status})`);
          }
        }

        await documentsApi.uploadComplete(workspaceId, initResp.document.id);
        setProgressText(`Queued ${file.name} for ingestion.`);
        await queryClient.invalidateQueries({ queryKey: ["documents", workspaceId] });
      } catch (err) {
        setError(err instanceof ApiError || err instanceof Error ? err.message : "Upload failed");
      }
    }
    setTimeout(() => setProgressText(null), 2500);
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragging(false);
    void uploadFiles(e.dataTransfer.files);
  };

  return (
    <div style={{ padding: "0.65rem 0.75rem", borderBottom: "1px solid var(--border-subtle)" }}>
      <div
        onDragOver={(e) => {
          e.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
        onClick={() => !disabled && fileInputRef.current?.click()}
        style={{
          border: `1px dashed ${dragging ? "#3b82f6" : "var(--border-subtle)"}`,
          background: dragging ? "rgba(59, 130, 246, 0.1)" : "var(--bg-primary)",
          borderRadius: 8,
          padding: "0.65rem",
          textAlign: "center",
          cursor: disabled ? "not-allowed" : "pointer",
          opacity: disabled ? 0.55 : 1,
        }}
      >
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept=".pdf,.md,.markdown,.txt,.docx"
          style={{ display: "none" }}
          onChange={(e) => {
            void uploadFiles(e.target.files);
            e.target.value = "";
          }}
        />
        <div style={{ display: "flex", alignItems: "center", justifyContent: "center", gap: 8 }}>
          <UploadCloud size={16} color="#93c5fd" />
          <span style={{ fontSize: "0.84rem", color: "var(--text-primary)" }}>
            Drop PDF, Markdown, TXT, or DOCX (max 50 MB)
          </span>
        </div>
      </div>
      {progressText && (
        <div style={{ fontSize: "0.78rem", color: "#93c5fd", marginTop: 6 }}>{progressText}</div>
      )}
      {error && (
        <div style={{ fontSize: "0.78rem", color: "#fca5a5", marginTop: 6 }}>{error}</div>
      )}
    </div>
  );
}
