"""Configure the two OpenAI-compatible endpoints without sharing credentials."""

import os
from typing import Literal, NamedTuple

from . import config

Mode = Literal["offline", "openai", "groq"]


class Provider(NamedTuple):
    """Describe an endpoint without retaining its secret."""

    base_url: str
    key_env: str
    default_model: str


PROVIDERS = {
    "openai": Provider("https://api.openai.com/v1", "OPENAI_API_KEY", "gpt-4.1-mini"),
    "groq": Provider(
        "https://api.groq.com/openai/v1", "GROQ_API_KEY", "qwen/qwen3.8-27b"
    ),
}


def completion_options(provider: Provider) -> dict:
    """Select the model and keep Qwen's JSON within the completion budget.

    Args:
        provider: Configuration for the active online planner.

    Returns:
        Chat completion arguments for the selected model.
    """
    model = os.getenv("PAGERZERO_MODEL", "").strip() or provider.default_model
    options = {"model": model}
    if provider == PROVIDERS["groq"] and model == provider.default_model:
        effort = (
            os.getenv("PAGERZERO_REASONING_EFFORT", "").strip() or config.QWEN_EFFORT
        )
        if effort not in {"none", "low", "medium", "high", "default"}:
            raise ValueError("Invalid PAGERZERO_REASONING_EFFORT")
        options["reasoning_effort"] = effort
        if effort not in ("none", "default"):
            options["extra_body"] = {"reasoning_format": "hidden"}
    return options
