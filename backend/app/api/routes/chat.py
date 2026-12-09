import json
import time
import uuid
from collections.abc import AsyncGenerator
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, DbSession, require_workspace_role
from app.core.config import get_settings
from app.core.db import AsyncSessionLocal
from app.core.rate_limit import enforce_sliding_window_rate_limit
from app.models.chat import ChatMessage, ChatSession, MessageCitation, MessageRole
from app.models.workspace import WorkspaceMember, WorkspaceRole
from app.schemas.chat import (
    ChatMessageResponse,
    ChatSessionCreate,
    ChatSessionResponse,
    ChatStreamRequest,
    MessageFeedbackRequest,
)
from app.services.chunker import estimate_tokens
from app.services.llm import get_llm_provider
from app.services.qa import MAX_HISTORY_TURNS, build_grounded_prompt, build_retrieval_query
from app.services.search import hybrid_search

router = APIRouter(prefix="/workspaces/{workspace_id}/chat", tags=["chat"])
settings = get_settings()

ViewerMember = Annotated[WorkspaceMember, Depends(require_workspace_role(WorkspaceRole.VIEWER))]


def _sse_frame(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


async def _get_workspace_session(
    db: AsyncSession, workspace_id: uuid.UUID, session_id: uuid.UUID
) -> ChatSession:
    stmt = select(ChatSession).where(
        ChatSession.id == session_id,
        ChatSession.workspace_id == workspace_id,
    )
    chat_session = (await db.execute(stmt)).scalar_one_or_none()
    if chat_session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found")
    return chat_session


@router.get("/sessions", response_model=list[ChatSessionResponse])
async def list_sessions(
    workspace_id: uuid.UUID,
    _: ViewerMember,
    db: DbSession,
) -> list[ChatSessionResponse]:
    """List chat sessions in a workspace ordered by most recently updated."""
    stmt = (
        select(ChatSession)
        .where(ChatSession.workspace_id == workspace_id)
        .order_by(ChatSession.updated_at.desc())
    )
    sessions = (await db.execute(stmt)).scalars().all()
    return [ChatSessionResponse.model_validate(s) for s in sessions]


@router.post("/sessions", response_model=ChatSessionResponse, status_code=status.HTTP_201_CREATED)
async def create_session(
    workspace_id: uuid.UUID,
    payload: ChatSessionCreate,
    _: ViewerMember,
    current_user: CurrentUser,
    db: DbSession,
) -> ChatSessionResponse:
    """Create a new conversation session in the workspace."""
    session_row = ChatSession(
        workspace_id=workspace_id,
        user_id=current_user.id,
        title=payload.title.strip(),
    )
    db.add(session_row)
    await db.commit()
    await db.refresh(session_row)
    return ChatSessionResponse.model_validate(session_row)


@router.get("/sessions/{session_id}/messages", response_model=list[ChatMessageResponse])
async def list_session_messages(
    workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    _: ViewerMember,
    db: DbSession,
) -> list[ChatMessageResponse]:
    """Return ordered messages and inline citations for a chat session."""
    await _get_workspace_session(db, workspace_id, session_id)
    stmt = (
        select(ChatMessage)
        .options(selectinload(ChatMessage.citations))
        .where(ChatMessage.session_id == session_id)
        .order_by(ChatMessage.created_at.asc())
    )
    messages = (await db.execute(stmt)).scalars().all()
    return [ChatMessageResponse.model_validate(m) for m in messages]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(
    workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    member: ViewerMember,
    current_user: CurrentUser,
    db: DbSession,
) -> None:
    """Delete a chat session (allowed for session creator or workspace Owner)."""
    chat_session = await _get_workspace_session(db, workspace_id, session_id)
    if chat_session.user_id != current_user.id and member.role != WorkspaceRole.OWNER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the session creator or workspace owner can delete this session",
        )
    await db.delete(chat_session)
    await db.commit()


@router.post("/messages/{message_id}/feedback", response_model=ChatMessageResponse)
async def submit_feedback(
    workspace_id: uuid.UUID,
    message_id: uuid.UUID,
    payload: MessageFeedbackRequest,
    _: ViewerMember,
    db: DbSession,
) -> ChatMessageResponse:
    """Record thumbs-up/down and citation accuracy feedback on an assistant message."""
    stmt = (
        select(ChatMessage)
        .options(selectinload(ChatMessage.citations))
        .join(ChatSession, ChatSession.id == ChatMessage.session_id)
        .where(
            ChatMessage.id == message_id,
            ChatSession.workspace_id == workspace_id,
        )
    )
    msg = (await db.execute(stmt)).scalar_one_or_none()
    if msg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")
    if msg.role != MessageRole.ASSISTANT:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Feedback can only be attached to assistant messages",
        )

    msg.feedback = None if payload.feedback == 0 else payload.feedback
    if payload.citation_accurate is not None:
        msg.citation_accurate = payload.citation_accurate
    await db.commit()
    await db.refresh(msg)
    return ChatMessageResponse.model_validate(msg)


@router.post("/stream")
async def stream_grounded_qa(
    workspace_id: uuid.UUID,
    payload: ChatStreamRequest,
    request: Request,
    _: ViewerMember,
    current_user: CurrentUser,
    db: DbSession,
) -> StreamingResponse:
    """Run hybrid retrieval and stream grounded, inline-cited QA over SSE."""
    await enforce_sliding_window_rate_limit(
        request=request,
        bucket="chat",
        subject_id=f"{workspace_id}:{current_user.id}",
        limit=settings.RATE_LIMIT_CHAT_PER_MIN,
    )

    if payload.session_id is not None:
        chat_session = await _get_workspace_session(db, workspace_id, payload.session_id)
    else:
        chat_session = ChatSession(
            workspace_id=workspace_id,
            user_id=current_user.id,
            title=payload.query.strip()[:80] or "New Conversation",
        )
        db.add(chat_session)
        await db.flush()

    session_id = chat_session.id
    history_stmt = (
        select(ChatMessage)
        .where(ChatMessage.session_id == session_id)
        .order_by(ChatMessage.created_at.desc())
        .limit(MAX_HISTORY_TURNS)
    )
    recent_history = list(reversed((await db.execute(history_stmt)).scalars().all()))

    retrieval_query = build_retrieval_query(payload.query, recent_history)
    search_resp = await hybrid_search(
        workspace_id=workspace_id,
        query=retrieval_query,
        document_ids=payload.document_ids,
        top_k=payload.top_k,
    )
    prompt_pkg = build_grounded_prompt(
        query=payload.query,
        hits=search_resp.results,
        history=recent_history,
    )

    # Persist the user turn immediately before streaming starts.
    user_msg = ChatMessage(
        session_id=session_id,
        role=MessageRole.USER,
        content=payload.query,
    )
    db.add(user_msg)
    await db.commit()

    llm = get_llm_provider()

    async def event_stream() -> AsyncGenerator[str, None]:
        started = time.perf_counter()
        ttft_ms: float | None = None
        chunks_out: list[str] = []
        prompt_tokens: int | None = None
        completion_tokens: int | None = None

        yield _sse_frame(
            "sources",
            {
                "session_id": str(session_id),
                "citations": prompt_pkg.citations,
            },
        )

        try:
            async for token_chunk in llm.stream_chat(
                system_prompt=prompt_pkg.system_prompt,
                messages=prompt_pkg.messages,
                max_tokens=700,
            ):
                if token_chunk.delta:
                    if ttft_ms is None:
                        ttft_ms = round((time.perf_counter() - started) * 1000, 2)
                    chunks_out.append(token_chunk.delta)
                    yield _sse_frame("token", {"delta": token_chunk.delta})
                if token_chunk.prompt_tokens is not None:
                    prompt_tokens = token_chunk.prompt_tokens
                if token_chunk.completion_tokens is not None:
                    completion_tokens = token_chunk.completion_tokens
        except (httpx.HTTPError, ValueError, RuntimeError) as exc:
            partial = "".join(chunks_out)
            yield _sse_frame(
                "error",
                {
                    "message": f"LLM streaming interrupted: {exc}",
                    "partial_content": partial,
                },
            )
            return

        full_text = "".join(chunks_out)
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        if completion_tokens is None:
            completion_tokens = estimate_tokens(full_text)
        if prompt_tokens is None:
            prompt_tokens = estimate_tokens(prompt_pkg.system_prompt) + sum(
                estimate_tokens(m["content"]) for m in prompt_pkg.messages
            )

        # Open a dedicated session inside the generator because FastAPI closes `db` on return.
        async with AsyncSessionLocal() as gen_db:
            assistant_msg = ChatMessage(
                session_id=session_id,
                role=MessageRole.ASSISTANT,
                content=full_text,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                ttft_ms=ttft_ms,
                latency_ms=latency_ms,
            )
            gen_db.add(assistant_msg)
            await gen_db.flush()

            for cite in prompt_pkg.citations:
                gen_db.add(
                    MessageCitation(
                        message_id=assistant_msg.id,
                        chunk_id=uuid.UUID(cite["chunk_id"]),
                        citation_index=cite["citation_index"],
                        document_id=uuid.UUID(cite["document_id"]),
                        filename=cite["filename"],
                        page_number=cite["page_number"],
                        section_heading=cite["section_heading"],
                        excerpt=cite["excerpt"],
                        bboxes=cite["bboxes"],
                    )
                )
            await gen_db.commit()
            message_id = assistant_msg.id

        yield _sse_frame(
            "done",
            {
                "session_id": str(session_id),
                "message_id": str(message_id),
                "ttft_ms": ttft_ms,
                "latency_ms": latency_ms,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
            },
        )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
