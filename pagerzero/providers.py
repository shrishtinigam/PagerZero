"""Configure the two OpenAI-compatible endpoints without sharing credentials."""

import os
from typing import Literal, NamedTuple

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


def completion_options(provider: Provider) -> dict[str, str]:
    """Select the model and keep Qwen's JSON within the completion budget.

    Args:
        provider: Configuration for the active online planner.

    Returns:
        Chat completion arguments for the selected model.
    """
    model = os.getenv("PAGERZERO_MODEL", "").strip() or provider.default_model
    options = {"model": model}
    if provider == PROVIDERS["groq"] and model == provider.default_model:
        options["reasoning_effort"] = "none"
    return options
