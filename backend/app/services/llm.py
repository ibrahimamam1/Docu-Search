import asyncio
import json
import re
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator
from dataclasses import dataclass

import httpx

from app.core.config import get_settings
from app.services.chunker import estimate_tokens

settings = get_settings()

_WORD_RE = re.compile(r"[a-z0-9_]+")
_SOURCE_BLOCK_RE = re.compile(
    r"\[(\d+)\]\s+\(Document:\s*(.+?),\s*Page:\s*(\d+)\)\n(.*?)(?=\n\[\d+\]\s+\(Document:|\Z)",
    re.DOTALL,
)
_QUERY_BLOCK_RE = re.compile(r"Question:\s*(.+)$", re.DOTALL)


@dataclass(frozen=True)
class LLMTokenChunk:
    delta: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class LLMProvider(ABC):
    """Streaming LLM interface supporting zero-cost local and free-tier cloud models."""

    @abstractmethod
    async def stream_chat(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_tokens: int = 700,
    ) -> AsyncGenerator[LLMTokenChunk, None]:
        """Yield incremental text deltas and optional final token usage counts."""
        yield LLMTokenChunk(delta="")


class ExtractiveLLMProvider(LLMProvider):
    """100% free, zero-dependency extractive synthesizer with inline [i] citations.

    Scores sentences from retrieved passages against the user's question so grounded QA,
    citation badges, and SSE streaming work out of the box without API keys.
    """

    async def stream_chat(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_tokens: int = 700,
    ) -> AsyncGenerator[LLMTokenChunk, None]:
        last_user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        q_match = _QUERY_BLOCK_RE.search(last_user)
        question = q_match.group(1).strip() if q_match else last_user
        q_terms = {t for t in _WORD_RE.findall(question.lower()) if len(t) > 2}

        sources = _SOURCE_BLOCK_RE.findall(last_user)
        prompt_tokens = estimate_tokens(system_prompt) + sum(
            estimate_tokens(m["content"]) for m in messages
        )

        if not sources:
            answer = (
                "I could not find supporting evidence in the selected documents "
                "to answer that question."
            )
        else:
            scored_sentences: list[tuple[int, int, str]] = []
            for idx_str, _doc_name, _page, body in sources:
                idx = int(idx_str)
                sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", body) if s.strip()]
                for sent in sentences:
                    s_terms = set(_WORD_RE.findall(sent.lower()))
                    overlap = len(q_terms & s_terms)
                    scored_sentences.append((overlap, -idx, f"{sent} [{idx}]"))

            scored_sentences.sort(key=lambda item: (item[0], item[1]), reverse=True)
            picked: list[str] = []
            used = 0
            for _, _, sent_with_cite in scored_sentences[:4]:
                tok = estimate_tokens(sent_with_cite)
                if picked and used + tok > max_tokens:
                    break
                picked.append(sent_with_cite)
                used += tok

            if not picked:
                answer = (
                    "I could not find supporting evidence in the selected documents "
                    "to answer that question."
                )
            else:
                answer = "Based on the retrieved documents:\n\n" + "\n\n".join(
                    f"- {line}" for line in picked
                )

        # Stream in small word-sized chunks so SSE behaves identically to a generative LLM.
        words = answer.split(" ")
        completion_tokens = estimate_tokens(answer)
        for i, word in enumerate(words):
            delta = word if i == 0 else f" {word}"
            is_last = i == len(words) - 1
            yield LLMTokenChunk(
                delta=delta,
                prompt_tokens=prompt_tokens if is_last else None,
                completion_tokens=completion_tokens if is_last else None,
            )
            await asyncio.sleep(0.005)


class OllamaLLMProvider(LLMProvider):
    """Local free LLM streaming via Ollama (/api/chat)."""

    def __init__(self, base_url: str, model: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model

    async def stream_chat(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_tokens: int = 700,
    ) -> AsyncGenerator[LLMTokenChunk, None]:
        payload = {
            "model": self.model,
            "stream": True,
            "options": {"num_predict": max_tokens},
            "messages": [{"role": "system", "content": system_prompt}, *messages],
        }
        async with httpx.AsyncClient(timeout=60.0) as client, client.stream(
            "POST", f"{self.base_url}/api/chat", json=payload
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line:
                    continue
                data = json.loads(line)
                delta = data.get("message", {}).get("content", "")
                done = bool(data.get("done"))
                if delta or done:
                    yield LLMTokenChunk(
                        delta=delta,
                        prompt_tokens=data.get("prompt_eval_count") if done else None,
                        completion_tokens=data.get("eval_count") if done else None,
                    )


class GroqLLMProvider(LLMProvider):
    """Free-tier OpenAI-compatible streaming via Groq API."""

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model = model

    async def stream_chat(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_tokens: int = 700,
    ) -> AsyncGenerator[LLMTokenChunk, None]:
        payload = {
            "model": self.model,
            "stream": True,
            "stream_options": {"include_usage": True},
            "max_tokens": max_tokens,
            "temperature": 0.1,
            "messages": [{"role": "system", "content": system_prompt}, *messages],
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        async with httpx.AsyncClient(timeout=60.0) as client, client.stream(
            "POST",
            "https://api.groq.com/openai/v1/chat/completions",
            json=payload,
            headers=headers,
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                raw = line[6:].strip()
                if raw == "[DONE]":
                    break
                data = json.loads(raw)
                usage = data.get("usage") or {}
                choices = data.get("choices") or []
                delta = choices[0].get("delta", {}).get("content", "") if choices else ""
                if delta or usage:
                    yield LLMTokenChunk(
                        delta=delta,
                        prompt_tokens=usage.get("prompt_tokens"),
                        completion_tokens=usage.get("completion_tokens"),
                    )


class GeminiLLMProvider(LLMProvider):
    """Free-tier streaming via Google AI Studio Gemini REST SSE."""

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model = model

    async def stream_chat(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_tokens: int = 700,
    ) -> AsyncGenerator[LLMTokenChunk, None]:
        contents = [
            {
                "role": "model" if m["role"] == "assistant" else "user",
                "parts": [{"text": m["content"]}],
            }
            for m in messages
        ]
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.1},
        }
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:streamGenerateContent?alt=sse&key={self.api_key}"
        )
        async with httpx.AsyncClient(timeout=60.0) as client, client.stream(
            "POST", url, json=payload
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data = json.loads(line[6:].strip())
                candidates = data.get("candidates") or []
                parts = (
                    candidates[0].get("content", {}).get("parts", []) if candidates else []
                )
                delta = "".join(p.get("text", "") for p in parts)
                usage = data.get("usageMetadata") or {}
                if delta or usage:
                    yield LLMTokenChunk(
                        delta=delta,
                        prompt_tokens=usage.get("promptTokenCount"),
                        completion_tokens=usage.get("candidatesTokenCount"),
                    )


def get_llm_provider() -> LLMProvider:
    """Resolve the active free LLM provider from configuration."""
    mode = settings.LLM_PROVIDER.lower()
    if mode == "gemini" or (mode == "auto" and settings.GEMINI_API_KEY):
        return GeminiLLMProvider(settings.GEMINI_API_KEY, settings.GEMINI_MODEL)
    if mode == "groq" or (mode == "auto" and settings.GROQ_API_KEY):
        return GroqLLMProvider(settings.GROQ_API_KEY, settings.GROQ_MODEL)
    if mode == "ollama" or (mode == "auto" and settings.OLLAMA_BASE_URL):
        return OllamaLLMProvider(settings.OLLAMA_BASE_URL, settings.OLLAMA_MODEL)
    return ExtractiveLLMProvider()
