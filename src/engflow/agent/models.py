"""Real model providers. Nothing here runs unless the caller passes live=True (the --live flag).

anthropic and bedrock are billed per token. gemini uses Google's free tier when the key's
project has no billing account (Google may use free-tier inputs and outputs to improve its
products, and people may read them: synthetic data only). ollama runs a model already on this
machine. Tests never construct any of these.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from strands.models import Model

from engflow.errors import EngflowError

DEFAULT_ANTHROPIC_MODEL = "claude-opus-5-5"
DEFAULT_OLLAMA_MODEL = "qwen2.5:7b"
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
OLLAMA_HOST = "http://127.0.0.1:11434"
# Ollama's default context is small and it silently drops the *start* of a longer prompt,
# which is where the system prompt and tool list live. Set it explicitly.
OLLAMA_CONTEXT_TOKENS = 16_384
OLLAMA_SEED = 7


class LiveModelRefused(EngflowError):
    code = "live_model_refused"


@dataclass(frozen=True)
class ModelChoice:
    provider: str  # "anthropic", "bedrock", "gemini" or "ollama"
    model_id: str
    region: str | None = None
    max_tokens: int = 16_000


def make_live_model(choice: ModelChoice, *, live: bool) -> Model:
    if not live:
        raise LiveModelRefused("live inference needs an explicit --live flag; it is billed")
    if choice.provider == "anthropic":
        from strands.models.anthropic import AnthropicModel

        # Credentials are resolved by the Anthropic SDK: ANTHROPIC_API_KEY, or a profile from
        # `ant auth login`. Nothing is read or stored by engflow.
        return AnthropicModel(model_id=choice.model_id, max_tokens=choice.max_tokens)
    if choice.provider == "bedrock":
        from strands.models.bedrock import BedrockModel

        if not choice.region:
            raise LiveModelRefused("Bedrock needs an explicit region")
        # Credentials come from the standard AWS chain (profile, SSO, environment).
        return BedrockModel(
            model_id=choice.model_id, region_name=choice.region, max_tokens=choice.max_tokens
        )
    if choice.provider == "gemini":
        from strands.models.gemini import GeminiModel

        # The google-genai SDK reads GEMINI_API_KEY or GOOGLE_API_KEY (GOOGLE_API_KEY wins if
        # both are set). engflow only checks that one is present; it never logs or stores it.
        if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
            raise LiveModelRefused(
                "no Gemini key in this terminal: run "
                '$env:GEMINI_API_KEY = Read-Host "Gemini API key" first, in the same window'
            )
        return GeminiModel(
            model_id=choice.model_id,
            params={"temperature": 0.0, "max_output_tokens": 2048, "seed": OLLAMA_SEED},
        )
    if choice.provider == "ollama":
        from strands.models.ollama import OllamaModel

        return OllamaModel(
            OLLAMA_HOST,
            model_id=choice.model_id,
            temperature=0.0,  # as repeatable as a local model allows; not a guarantee
            max_tokens=2048,
            keep_alive="10m",
            options={"num_ctx": OLLAMA_CONTEXT_TOKENS, "seed": OLLAMA_SEED},
        )
    raise LiveModelRefused(f"unknown provider {choice.provider!r}")


def default_model_id(provider: str) -> str:
    return {
        "anthropic": DEFAULT_ANTHROPIC_MODEL,
        "gemini": DEFAULT_GEMINI_MODEL,
        "ollama": DEFAULT_OLLAMA_MODEL,
    }.get(provider, "")
