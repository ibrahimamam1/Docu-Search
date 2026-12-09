from dataclasses import dataclass

from app.models.chat import ChatMessage
from app.schemas.search import SearchResultItem
from app.services.chunker import estimate_tokens

SYSTEM_PROMPT = (
    "You are a precise document intelligence assistant. Answer the user's question "
    "EXCLUSIVELY using the numbered source excerpts provided below.\n"
    "Rules:\n"
    "1. Attach inline citation markers like [1] or [2] immediately after every factual claim.\n"
    "2. Never invent facts, numbers, or citations not present in the excerpts.\n"
    "3. If the excerpts do not contain enough evidence to answer, explicitly state that "
    "the selected documents do not contain supporting evidence."
)

HISTORY_TOKEN_BUDGET = 800
CONTEXT_TOKEN_BUDGET = 2400
MAX_HISTORY_TURNS = 6


@dataclass(frozen=True)
class GroundedPromptPackage:
    system_prompt: str
    messages: list[dict[str, str]]
    citations: list[dict]


def build_retrieval_query(query: str, history: list[ChatMessage]) -> str:
    """Enrich short follow-up questions with the previous user question for retrieval."""
    if len(query.split()) <= 6:
        prev_user = next(
            (m.content for m in reversed(history) if m.role.value == "user"),
            None,
        )
        if prev_user:
            return f"{prev_user} {query}"
    return query


def build_grounded_prompt(
    *,
    query: str,
    hits: list[SearchResultItem],
    history: list[ChatMessage],
) -> GroundedPromptPackage:
    """Assemble token-budgeted history, numbered source chunks, and citation payloads."""
    trimmed_history: list[dict[str, str]] = []
    used_history_tokens = 0
    for msg in reversed(history[-MAX_HISTORY_TURNS:]):
        tok = estimate_tokens(msg.content)
        if trimmed_history and used_history_tokens + tok > HISTORY_TOKEN_BUDGET:
            break
        trimmed_history.insert(0, {"role": msg.role.value, "content": msg.content})
        used_history_tokens += tok

    context_blocks: list[str] = []
    citations: list[dict] = []
    used_context_tokens = 0

    for hit in hits:
        idx = len(citations) + 1
        block = f"[{idx}] (Document: {hit.filename}, Page: {hit.page_number})\n{hit.raw_text}"
        tok = estimate_tokens(block)
        if context_blocks and used_context_tokens + tok > CONTEXT_TOKEN_BUDGET:
            break
        context_blocks.append(block)
        used_context_tokens += tok
        citations.append(
            {
                "citation_index": idx,
                "chunk_id": str(hit.chunk_id),
                "document_id": str(hit.document_id),
                "filename": hit.filename,
                "page_number": hit.page_number,
                "section_heading": hit.section_heading,
                "excerpt": hit.raw_text[:300],
                "bboxes": [b.model_dump() for b in hit.bboxes],
            }
        )

    if context_blocks:
        sources_text = "\n\n".join(context_blocks)
        user_turn = f"Source Excerpts:\n{sources_text}\n\nQuestion: {query}"
    else:
        user_turn = f"Source Excerpts:\n(None found)\n\nQuestion: {query}"

    return GroundedPromptPackage(
        system_prompt=SYSTEM_PROMPT,
        messages=[*trimmed_history, {"role": "user", "content": user_turn}],
        citations=citations,
    )
