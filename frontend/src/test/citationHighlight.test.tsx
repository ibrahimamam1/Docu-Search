import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as clientModule from "../api/client";
import { ChatPanel } from "../components/ChatPanel";
import { DocumentViewer } from "../components/DocumentViewer";
import { useViewerStore } from "../stores/viewerStore";
import type { DocumentItem } from "../types/api";

const docPdf: DocumentItem = {
  id: "doc-1",
  workspace_id: "ws-1",
  uploaded_by: "user-1",
  filename: "architecture.pdf",
  mime_type: "application/pdf",
  file_size: 2048,
  sha256: "a".repeat(64),
  page_count: 5,
  status: "ready",
  error_message: null,
  created_at: "2026-12-09T00:00:00Z",
  updated_at: "2026-12-09T00:00:00Z",
};

describe("Citation click-to-highlight synchronization", () => {
  beforeEach(() => {
    useViewerStore.setState({
      activeWorkspaceId: "ws-1",
      activeSessionId: "sess-1",
      activeDocumentId: null,
      targetPage: 1,
      highlightBBoxes: [],
      highlightExcerpt: null,
      highlightPulseKey: 0,
      scopeMode: "all",
    });
  });

  it("switches DocumentViewer to cited file, jumps to page, and renders normalized highlight boxes", async () => {
    vi.spyOn(clientModule.chatApi, "listSessions").mockResolvedValue([
      {
        id: "sess-1",
        workspace_id: "ws-1",
        user_id: "user-1",
        title: "Architecture",
        created_at: "2026-12-09T00:00:00Z",
        updated_at: "2026-12-09T00:00:00Z",
      },
    ]);
    vi.spyOn(clientModule.chatApi, "listMessages").mockResolvedValue([
      {
        id: "msg-1",
        session_id: "sess-1",
        role: "assistant",
        content: "Hybrid search uses RRF [1].",
        prompt_tokens: 100,
        completion_tokens: 20,
        ttft_ms: 40,
        latency_ms: 120,
        feedback: null,
        citation_accurate: null,
        created_at: "2026-12-09T00:00:01Z",
        citations: [
          {
            citation_index: 1,
            chunk_id: "chunk-1",
            document_id: "doc-1",
            filename: "architecture.pdf",
            page_number: 3,
            section_heading: "Hybrid Search",
            excerpt: "Hybrid search uses Reciprocal Rank Fusion.",
            bboxes: [{ page: 3, x: 0.1, y: 0.25, w: 0.8, h: 0.15 }],
          },
        ],
      },
    ]);
    vi.spyOn(clientModule.documentsApi, "getViewUrl").mockResolvedValue({
      url: "https://example.test/presigned.pdf",
      expires_in: 900,
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    function SplitHarness() {
      const activeId = useViewerStore((s) => s.activeDocumentId);
      const activeDoc = activeId === docPdf.id ? docPdf : null;
      return (
        <div>
          <DocumentViewer workspaceId="ws-1" document={activeDoc} />
          <ChatPanel workspaceId="ws-1" documents={[docPdf]} />
        </div>
      );
    }

    render(
      <QueryClientProvider client={qc}>
        <SplitHarness />
      </QueryClientProvider>,
    );

    const citeButton = await screen.findByRole("button", { name: "[1]" });
    await userEvent.click(citeButton);

    expect(await screen.findByTestId("mock-pdf-page")).toHaveTextContent("Page 3");
    const layer = screen.getByTestId("pdf-highlight-layer");
    const boxes = layer.querySelectorAll(".citation-highlight-box");
    expect(boxes).toHaveLength(1);
    expect(boxes[0]).toHaveStyle({ left: "10%", top: "25%", width: "80%", height: "15%" });
  });
});
