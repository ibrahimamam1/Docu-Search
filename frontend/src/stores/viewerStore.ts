import { create } from "zustand";
import type { BBoxItem, Citation } from "../types/api";

export type SearchScopeMode = "all" | "active";

interface ViewerState {
  activeWorkspaceId: string | null;
  activeSessionId: string | null;
  activeDocumentId: string | null;
  targetPage: number;
  highlightBBoxes: BBoxItem[];
  highlightExcerpt: string | null;
  highlightPulseKey: number;
  scopeMode: SearchScopeMode;

  setWorkspace: (workspaceId: string | null) => void;
  setSessionId: (sessionId: string | null) => void;
  openDocument: (documentId: string, page?: number) => void;
  jumpToCitation: (citation: Pick<Citation, "document_id" | "page_number" | "bboxes" | "excerpt">) => void;
  setTargetPage: (page: number) => void;
  setScopeMode: (mode: SearchScopeMode) => void;
  clearHighlight: () => void;
}

export const useViewerStore = create<ViewerState>((set) => ({
  activeWorkspaceId: null,
  activeSessionId: null,
  activeDocumentId: null,
  targetPage: 1,
  highlightBBoxes: [],
  highlightExcerpt: null,
  highlightPulseKey: 0,
  scopeMode: "all",

  setWorkspace: (workspaceId) =>
    set({
      activeWorkspaceId: workspaceId,
      activeSessionId: null,
      activeDocumentId: null,
      targetPage: 1,
      highlightBBoxes: [],
      highlightExcerpt: null,
    }),

  setSessionId: (sessionId) => set({ activeSessionId: sessionId }),

  openDocument: (documentId, page = 1) =>
    set({
      activeDocumentId: documentId,
      targetPage: page,
      highlightBBoxes: [],
      highlightExcerpt: null,
    }),

  jumpToCitation: (citation) =>
    set((state) => ({
      activeDocumentId: citation.document_id,
      targetPage: citation.page_number || 1,
      highlightBBoxes: citation.bboxes ?? [],
      highlightExcerpt: citation.excerpt,
      highlightPulseKey: state.highlightPulseKey + 1,
    })),

  setTargetPage: (page) => set({ targetPage: Math.max(1, page) }),
  setScopeMode: (scopeMode) => set({ scopeMode }),
  clearHighlight: () => set({ highlightBBoxes: [], highlightExcerpt: null }),
}));
