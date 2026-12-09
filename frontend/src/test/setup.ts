import "@testing-library/jest-dom";
import React from "react";
import { vi } from "vitest";

// Mock react-pdf in jsdom unit tests so PDF.js canvas doesn't require browser workers
vi.mock("react-pdf", () => ({
  pdfjs: { GlobalWorkerOptions: { workerSrc: "" } },
  Document: ({ children }: { children: React.ReactNode }) =>
    React.createElement("div", { "data-testid": "mock-pdf-document" }, children),
  Page: ({ pageNumber }: { pageNumber: number }) =>
    React.createElement("div", { "data-testid": "mock-pdf-page" }, `Page ${pageNumber}`),
}));
