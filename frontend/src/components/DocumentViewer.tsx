import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, ExternalLink, FileCode2, ZoomIn, ZoomOut } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { Document as PdfDocument, Page as PdfPage, pdfjs } from "react-pdf";
import "react-pdf/dist/Page/AnnotationLayer.css";
import "react-pdf/dist/Page/TextLayer.css";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { documentsApi } from "../api/client";
import { useViewerStore } from "../stores/viewerStore";
import type { DocumentItem } from "../types/api";

pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url,
).toString();

export function DocumentViewer({
  workspaceId,
  document,
}: {
  workspaceId: string;
  document: DocumentItem | null;
}) {
  const targetPage = useViewerStore((s) => s.targetPage);
  const setTargetPage = useViewerStore((s) => s.setTargetPage);
  const highlightBBoxes = useViewerStore((s) => s.highlightBBoxes);
  const highlightExcerpt = useViewerStore((s) => s.highlightExcerpt);
  const highlightPulseKey = useViewerStore((s) => s.highlightPulseKey);
  const clearHighlight = useViewerStore((s) => s.clearHighlight);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const [containerWidth, setContainerWidth] = useState(540);
  const [numPages, setNumPages] = useState<number>(1);
  const [zoom, setZoom] = useState(1.0);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width;
      if (width && width > 100) {
        setContainerWidth(Math.floor(width - 32));
      }
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const viewUrlQuery = useQuery({
    queryKey: ["view-url", workspaceId, document?.id],
    queryFn: () => documentsApi.getViewUrl(workspaceId, document!.id),
    enabled: Boolean(document),
    staleTime: 10 * 60 * 1000,
  });

  const isPdf = document?.mime_type === "application/pdf";
  const isText =
    document?.mime_type === "text/markdown" ||
    document?.mime_type === "text/x-markdown" ||
    document?.mime_type === "text/plain";

  const textQuery = useQuery({
    queryKey: ["doc-text", document?.id, viewUrlQuery.data?.url],
    queryFn: async () => {
      const resp = await fetch(viewUrlQuery.data!.url);
      if (!resp.ok) throw new Error("Failed to fetch document content");
      return resp.text();
    },
    enabled: Boolean(isText && viewUrlQuery.data?.url),
  });

  if (!document) {
    return (
      <div
        style={{
          flex: 1,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          color: "var(--text-secondary)",
          padding: "2rem",
          textAlign: "center",
        }}
      >
        <FileCode2 size={34} style={{ marginBottom: 10, opacity: 0.6 }} />
        <div style={{ fontSize: "0.95rem" }}>
          Select a document or click any inline citation <code>[1]</code> to inspect the source passage.
        </div>
      </div>
    );
  }

  const pageHighlights = highlightBBoxes.filter((b) => b.page === targetPage);

  return (
    <div style={{ display: "flex", flexDirection: "column", flex: 1, minHeight: 0 }}>
      {/* Viewer Toolbar */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          padding: "0.45rem 0.75rem",
          borderBottom: "1px solid var(--border-subtle)",
          background: "var(--bg-secondary)",
          fontSize: "0.82rem",
          gap: 8,
        }}
      >
        <div
          style={{
            fontWeight: 600,
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
          }}
        >
          {document.filename}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0 }}>
          {isPdf && (
            <>
              <button
                type="button"
                aria-label="Previous page"
                disabled={targetPage <= 1}
                onClick={() => setTargetPage(targetPage - 1)}
                style={toolbarBtnStyle}
              >
                <ChevronLeft size={14} />
              </button>
              <span style={{ color: "var(--text-secondary)" }}>
                Page {targetPage} / {numPages}
              </span>
              <button
                type="button"
                aria-label="Next page"
                disabled={targetPage >= numPages}
                onClick={() => setTargetPage(targetPage + 1)}
                style={toolbarBtnStyle}
              >
                <ChevronRight size={14} />
              </button>
              <button
                type="button"
                aria-label="Zoom out"
                onClick={() => setZoom((z) => Math.max(0.6, +(z - 0.15).toFixed(2)))}
                style={toolbarBtnStyle}
              >
                <ZoomOut size={14} />
              </button>
              <button
                type="button"
                aria-label="Zoom in"
                onClick={() => setZoom((z) => Math.min(2.0, +(z + 0.15).toFixed(2)))}
                style={toolbarBtnStyle}
              >
                <ZoomIn size={14} />
              </button>
            </>
          )}
          {viewUrlQuery.data?.url && (
            <a
              href={viewUrlQuery.data.url}
              target="_blank"
              rel="noreferrer"
              title="Open presigned URL"
              style={{ ...toolbarBtnStyle, textDecoration: "none", color: "var(--text-secondary)" }}
            >
              <ExternalLink size={14} />
            </a>
          )}
        </div>
      </div>

      {/* Cited Excerpt Banner */}
      {highlightExcerpt && (
        <div
          style={{
            padding: "0.5rem 0.75rem",
            background: "rgba(245, 158, 11, 0.12)",
            borderBottom: "1px solid rgba(245, 158, 11, 0.35)",
            fontSize: "0.8rem",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "flex-start",
            gap: 8,
          }}
        >
          <div>
            <strong style={{ color: "#fcd34d" }}>Cited passage (Page {targetPage}):</strong>{" "}
            <span style={{ color: "var(--text-primary)" }}>{highlightExcerpt}</span>
          </div>
          <button
            type="button"
            onClick={clearHighlight}
            style={{
              background: "transparent",
              border: "none",
              color: "#fcd34d",
              fontSize: "0.75rem",
              flexShrink: 0,
            }}
          >
            Clear
          </button>
        </div>
      )}

      {/* Body */}
      <div
        ref={containerRef}
        style={{
          flex: 1,
          overflow: "auto",
          padding: "1rem",
          background: "#090d14",
        }}
      >
        {viewUrlQuery.isLoading && (
          <div style={{ color: "var(--text-secondary)", fontSize: "0.85rem" }}>
            Loading presigned viewer URL...
          </div>
        )}

        {isPdf && viewUrlQuery.data?.url && (
          <div style={{ display: "flex", justifyContent: "center" }}>
            <PdfDocument
              file={viewUrlQuery.data.url}
              onLoadSuccess={({ numPages: total }) => setNumPages(total)}
              loading={<div style={{ color: "var(--text-secondary)" }}>Rendering PDF...</div>}
            >
              <div style={{ position: "relative", display: "inline-block" }}>
                <PdfPage
                  pageNumber={targetPage}
                  width={Math.floor(containerWidth * zoom)}
                  renderTextLayer
                  renderAnnotationLayer
                />
                {/* Normalized bounding-box highlight overlay */}
                <div
                  data-testid="pdf-highlight-layer"
                  style={{
                    position: "absolute",
                    inset: 0,
                    pointerEvents: "none",
                    zIndex: 10,
                  }}
                >
                  {pageHighlights.map((box, idx) => (
                    <div
                      key={`${highlightPulseKey}-${idx}`}
                      className="citation-highlight-box"
                      style={{
                        left: `${box.x * 100}%`,
                        top: `${box.y * 100}%`,
                        width: `${box.w * 100}%`,
                        height: `${box.h * 100}%`,
                      }}
                    />
                  ))}
                </div>
              </div>
            </PdfDocument>
          </div>
        )}

        {isText && (
          <div className="markdown-body" style={{ maxWidth: 760, margin: "0 auto" }}>
            {textQuery.isLoading ? (
              <div style={{ color: "var(--text-secondary)" }}>Loading document text...</div>
            ) : document.mime_type === "text/plain" ? (
              <pre style={{ whiteSpace: "pre-wrap", fontFamily: "inherit" }}>
                {textQuery.data}
              </pre>
            ) : (
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{textQuery.data ?? ""}</ReactMarkdown>
            )}
          </div>
        )}

        {!isPdf && !isText && viewUrlQuery.data?.url && (
          <div style={{ color: "var(--text-secondary)", fontSize: "0.9rem" }}>
            Inline rendering is available for PDF, Markdown, and TXT files.{" "}
            <a
              href={viewUrlQuery.data.url}
              target="_blank"
              rel="noreferrer"
              style={{ color: "#93c5fd" }}
            >
              Download {document.filename}
            </a>
          </div>
        )}
      </div>
    </div>
  );
}

const toolbarBtnStyle = {
  background: "var(--bg-tertiary)",
  border: "1px solid var(--border-subtle)",
  borderRadius: 5,
  padding: "0.2rem 0.4rem",
  color: "var(--text-primary)",
  display: "inline-flex",
  alignItems: "center",
} as const;
