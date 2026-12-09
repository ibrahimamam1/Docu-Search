import io
import re
from dataclasses import dataclass

import docx
import pymupdf

from app.services.chunker import ExtractedBlock, NormalizedBBox


class UnparseableDocumentError(Exception):
    """Permanent parsing error (corrupted file, encrypted PDF, unsupported structure)."""


@dataclass(frozen=True)
class ParsedDocument:
    page_count: int
    blocks: list[ExtractedBlock]


_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")


def _parse_pdf(raw_bytes: bytes) -> ParsedDocument:
    """Extract layout-aware text blocks and normalized bounding boxes from a PDF."""
    try:
        pdf = pymupdf.open(stream=raw_bytes, filetype="pdf")
    except Exception as exc:
        raise UnparseableDocumentError(f"Unable to open PDF: {exc}") from exc

    try:
        if pdf.needs_pass:
            raise UnparseableDocumentError("Encrypted PDFs are not supported")

        blocks: list[ExtractedBlock] = []
        page_count = pdf.page_count

        for page_idx in range(page_count):
            page = pdf.load_page(page_idx)
            page_rect = page.rect
            width = max(page_rect.width, 1.0)
            height = max(page_rect.height, 1.0)

            page_dict = page.get_text("dict")
            text_blocks = [
                b for b in page_dict.get("blocks", []) if b.get("type") == 0 and b.get("lines")
            ]

            # Sort top-to-bottom, left-to-right for reading order.
            text_blocks.sort(key=lambda b: (round(b["bbox"][1] / 10), b["bbox"][0]))

            for blk in text_blocks:
                lines_text: list[str] = []
                max_font_size = 0.0
                is_bold = False
                for line in blk.get("lines", []):
                    spans_text: list[str] = []
                    for span in line.get("spans", []):
                        txt = span.get("text", "")
                        if txt.strip():
                            spans_text.append(txt)
                            max_font_size = max(max_font_size, float(span.get("size", 0.0)))
                            if span.get("flags", 0) & 16:  # PyMuPDF bold flag
                                is_bold = True
                    if spans_text:
                        lines_text.append(" ".join(spans_text).strip())

                block_text = "\n".join(lines_text).strip()
                if not block_text:
                    continue

                x0, y0, x1, y1 = blk["bbox"]
                norm_bbox = NormalizedBBox(
                    page=page_idx + 1,
                    x=max(0.0, min(1.0, x0 / width)),
                    y=max(0.0, min(1.0, y0 / height)),
                    w=max(0.0, min(1.0, (x1 - x0) / width)),
                    h=max(0.0, min(1.0, (y1 - y0) / height)),
                )

                is_heading = (max_font_size >= 14.0 or (is_bold and len(block_text) < 100)) and (
                    "\n" not in block_text
                )
                blocks.append(
                    ExtractedBlock(
                        text=block_text,
                        page_number=page_idx + 1,
                        role="heading" if is_heading else "paragraph",
                        bbox=norm_bbox,
                    )
                )

        if not blocks:
            raise UnparseableDocumentError("No extractable text found in PDF")
        return ParsedDocument(page_count=page_count, blocks=blocks)
    finally:
        pdf.close()


def _parse_markdown_or_text(raw_bytes: bytes) -> ParsedDocument:
    """Parse Markdown or plain text while preserving headings and table blocks."""
    try:
        content = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        content = raw_bytes.decode("latin-1")

    lines = content.splitlines()
    blocks: list[ExtractedBlock] = []
    para_buf: list[str] = []
    table_buf: list[str] = []

    def _flush_para() -> None:
        if para_buf:
            text = "\n".join(para_buf).strip()
            if text:
                blocks.append(ExtractedBlock(text=text, page_number=1, role="paragraph"))
            para_buf.clear()

    def _flush_table() -> None:
        if table_buf:
            blocks.append(ExtractedBlock(text="\n".join(table_buf), page_number=1, role="table"))
            table_buf.clear()

    for line in lines:
        stripped = line.strip()
        heading_match = _MD_HEADING_RE.match(stripped)
        if heading_match:
            _flush_table()
            _flush_para()
            blocks.append(
                ExtractedBlock(
                    text=heading_match.group(2).strip(),
                    page_number=1,
                    role="heading",
                )
            )
            continue

        if stripped.startswith("|") and stripped.endswith("|"):
            _flush_para()
            table_buf.append(line)
            continue

        _flush_table()
        if not stripped:
            _flush_para()
        else:
            para_buf.append(line)

    _flush_table()
    _flush_para()

    if not blocks:
        raise UnparseableDocumentError("Document contains no extractable text")
    return ParsedDocument(page_count=1, blocks=blocks)


def _parse_docx(raw_bytes: bytes) -> ParsedDocument:
    """Extract headings and paragraphs from a DOCX file."""
    try:
        doc = docx.Document(io.BytesIO(raw_bytes))
    except Exception as exc:
        raise UnparseableDocumentError(f"Unable to open DOCX: {exc}") from exc

    blocks: list[ExtractedBlock] = []
    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        style_name = (para.style.name or "").lower() if para.style else ""
        role = "heading" if "heading" in style_name else "paragraph"
        blocks.append(ExtractedBlock(text=text, page_number=1, role=role))

    for table in doc.tables:
        rows_text = [" | ".join(cell.text.strip() for cell in row.cells) for row in table.rows]
        table_str = "\n".join(r for r in rows_text if r.strip())
        if table_str:
            blocks.append(ExtractedBlock(text=table_str, page_number=1, role="table"))

    if not blocks:
        raise UnparseableDocumentError("DOCX contains no extractable text")
    return ParsedDocument(page_count=1, blocks=blocks)


def parse_document_bytes(raw_bytes: bytes, mime_type: str) -> ParsedDocument:
    """Dispatch document extraction based on MIME type."""
    if mime_type == "application/pdf":
        return _parse_pdf(raw_bytes)
    if mime_type in {"text/markdown", "text/x-markdown", "text/plain"}:
        return _parse_markdown_or_text(raw_bytes)
    if mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        return _parse_docx(raw_bytes)
    raise UnparseableDocumentError(f"Unsupported MIME type: {mime_type}")
