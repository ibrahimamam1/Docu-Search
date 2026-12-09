import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class NormalizedBBox:
    """Page-normalized bounding box (values in 0..1 relative to page width/height)."""

    page: int
    x: float
    y: float
    w: float
    h: float

    def to_dict(self) -> dict[str, float | int]:
        return {
            "page": self.page,
            "x": round(self.x, 4),
            "y": round(self.y, 4),
            "w": round(self.w, 4),
            "h": round(self.h, 4),
        }


@dataclass(frozen=True)
class ExtractedBlock:
    """Layout-aware text block extracted from a PDF, Markdown, TXT, or DOCX file."""

    text: str
    page_number: int
    role: str = "paragraph"  # heading | paragraph | table
    section_heading: str | None = None
    bbox: NormalizedBBox | None = None


@dataclass
class TextChunk:
    """Retrieval-ready chunk carrying positional metadata for citation highlighting."""

    chunk_index: int
    raw_text: str
    indexed_text: str
    section_heading: str | None
    page_number: int
    bboxes: list[dict[str, float | int]] = field(default_factory=list)


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")


def estimate_tokens(text: str) -> int:
    """Fast heuristic token estimator (~4 chars per token for English prose)."""
    return max(1, (len(text) + 3) // 4)


def _split_long_text(text: str, max_tokens: int) -> list[str]:
    """Split an oversized paragraph on sentence boundaries without tearing words."""
    if estimate_tokens(text) <= max_tokens:
        return [text]

    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text) if s.strip()]
    parts: list[str] = []
    current: list[str] = []
    current_tokens = 0

    for sent in sentences:
        sent_tokens = estimate_tokens(sent)
        if current and current_tokens + sent_tokens > max_tokens:
            parts.append(" ".join(current))
            current = [sent]
            current_tokens = sent_tokens
        else:
            current.append(sent)
            current_tokens += sent_tokens

    if current:
        parts.append(" ".join(current))
    return parts


def chunk_blocks(
    blocks: list[ExtractedBlock],
    *,
    filename: str,
    target_tokens: int = 380,
    overlap_tokens: int = 50,
) -> list[TextChunk]:
    """Group extracted blocks into overlapping, structure-aware chunks.

    - Respects headings and keeps tables intact whenever possible.
    - Prepends document filename + active section heading to `indexed_text`
      so embeddings retain context even for short passages.
    - Preserves normalized bounding boxes per chunk for UI citation highlighting.
    """
    if not blocks:
        return []

    # Expand any single huge paragraph block along sentence boundaries while keeping its bbox.
    normalized_blocks: list[ExtractedBlock] = []
    for blk in blocks:
        cleaned = blk.text.strip()
        if not cleaned:
            continue
        if blk.role != "table" and estimate_tokens(cleaned) > target_tokens:
            for part in _split_long_text(cleaned, target_tokens):
                normalized_blocks.append(
                    ExtractedBlock(
                        text=part,
                        page_number=blk.page_number,
                        role=blk.role,
                        section_heading=blk.section_heading,
                        bbox=blk.bbox,
                    )
                )
        else:
            normalized_blocks.append(
                ExtractedBlock(
                    text=cleaned,
                    page_number=blk.page_number,
                    role=blk.role,
                    section_heading=blk.section_heading,
                    bbox=blk.bbox,
                )
            )

    chunks: list[TextChunk] = []
    buffer: list[ExtractedBlock] = []
    buffer_tokens = 0
    active_heading: str | None = None

    def _flush() -> None:
        nonlocal buffer, buffer_tokens
        if not buffer:
            return
        raw_text = "\n\n".join(b.text for b in buffer)
        heading = buffer[0].section_heading or active_heading
        page_number = buffer[0].page_number
        bboxes = [b.bbox.to_dict() for b in buffer if b.bbox is not None]
        prefix_parts = [f"Document: {filename}"]
        if heading:
            prefix_parts.append(f"Section: {heading}")
        indexed_text = "\n".join(prefix_parts) + f"\n\n{raw_text}"

        chunks.append(
            TextChunk(
                chunk_index=len(chunks),
                raw_text=raw_text,
                indexed_text=indexed_text,
                section_heading=heading,
                page_number=page_number,
                bboxes=bboxes,
            )
        )

        # Carry trailing blocks up to `overlap_tokens` into the next chunk.
        overlap_buf: list[ExtractedBlock] = []
        overlap_tok = 0
        for b in reversed(buffer):
            b_tok = estimate_tokens(b.text)
            if overlap_buf and overlap_tok + b_tok > overlap_tokens:
                break
            if b_tok <= overlap_tokens:
                overlap_buf.insert(0, b)
                overlap_tok += b_tok
            else:
                break
        buffer = overlap_buf
        buffer_tokens = overlap_tok

    for blk in normalized_blocks:
        if blk.role == "heading":
            # Flush previous section if it already holds substantial content.
            if buffer and buffer_tokens >= target_tokens // 2:
                _flush()
                buffer = []
                buffer_tokens = 0
            active_heading = blk.text.lstrip("# ").strip()

        blk_with_heading = ExtractedBlock(
            text=blk.text,
            page_number=blk.page_number,
            role=blk.role,
            section_heading=blk.section_heading or active_heading,
            bbox=blk.bbox,
        )
        blk_tokens = estimate_tokens(blk.text)

        # Keep chunks scoped to a single page so page numbers and bbox highlights stay exact.
        if buffer and blk_with_heading.page_number != buffer[-1].page_number:
            _flush()
            buffer = []
            buffer_tokens = 0
        elif buffer and buffer_tokens + blk_tokens > target_tokens:
            _flush()
            # If the buffered overlap still leaves us over target, clear overlap to make progress.
            if buffer and buffer_tokens + blk_tokens > target_tokens * 1.25:
                buffer = []
                buffer_tokens = 0

        buffer.append(blk_with_heading)
        buffer_tokens += blk_tokens

    if buffer:
        _flush()

    return chunks
