"""Live model providers. Constructing one costs nothing; calling it is billed.

Nothing in this module runs unless the caller passes live=True, which the CLI exposes only as
an explicit --live flag. Tests never construct these.
"""

from __future__ import annotations

from dataclasses import dataclass

from strands.models import Model

DEFAULT_ANTHROPIC_MODEL = "claude-opus-5-5"


class LiveModelRefused(RuntimeError):
    pass


@dataclass(frozen=True)
class ModelChoice:
    provider: str  # "anthropic" or "bedrock"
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
    raise LiveModelRefused(f"unknown provider {choice.provider!r}")
