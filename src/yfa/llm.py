"""LLM factory — binds to any OpenAI-compatible endpoint."""

from __future__ import annotations

from langchain_openai import ChatOpenAI

from yfa.config import Settings, get_settings


def get_llm(settings: Settings | None = None, **overrides) -> ChatOpenAI:
    """Build a ChatOpenAI client pointed at the configured base URL.

    Works with OpenAI, Ollama, vLLM, LM Studio, OpenRouter, Together, Groq, etc.
    """
    settings = settings or get_settings()
    params = dict(
        model=settings.llm_model,
        temperature=settings.llm_temperature,
        base_url=settings.openai_base_url,
        api_key=settings.openai_api_key,
    )
    params.update(overrides)
    return ChatOpenAI(**params)
