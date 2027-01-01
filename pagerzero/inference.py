"""Share structured inference and a single request budget across graph nodes."""

import json
from dataclasses import dataclass

from openai import AsyncOpenAI, BadRequestError
from pydantic import BaseModel

from . import config
from .providers import Provider, completion_options


class Exhausted(Exception):
    """The next request would exceed an investigation budget."""


@dataclass
class Budget:
    """Count every SDK attempt, including repairs and evaluator turns."""

    max_calls: int = config.LLM_CALLS
    max_tokens: int = config.TOKEN_BUDGET
    calls: int = 0
    tokens: int | None = 0
    charged: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    truncated: int = 0

    def reserve(self, messages: list, fmt: dict) -> int:
        """Reserve a conservative input allowance and cap completion size."""
        if self.calls >= self.max_calls:
            raise Exhausted("llm_calls")
        # Provider tokenizers differ. Reserve one token per serialized UTF-8
        # byte plus framing, then settle against provider-reported usage.
        size = (
            len(json.dumps([messages, fmt], ensure_ascii=False).encode())
            + config.MESSAGE_OVERHEAD
        )
        cap = min(config.COMPLETION_TOKENS, self.max_tokens - self.charged - size)
        if cap < 1:
            raise Exhausted("tokens")
        self.calls += 1
        self.charged += size + cap
        return cap


async def complete[T: BaseModel](
    client: AsyncOpenAI,
    provider: Provider,
    budget: Budget,
    model: type[T],
    prompt: str,
    context: dict,
    schema: dict,
) -> T | None:
    """Request one validated object with bounded format repairs."""
    options = completion_options(provider)
    if options["model"] == provider.default_model:
        fmt = {
            "type": "json_schema",
            "json_schema": {
                "name": model.__name__.lower(),
                "strict": True,
                "schema": schema,
            },
        }
    else:
        fmt = {"type": "json_object"}
        prompt += "\nMatch this schema: " + json.dumps(schema)
    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
    ]
    for attempt in range(config.FORMAT_REPAIRS + 1):
        before = budget.charged
        cap = budget.reserve(messages, fmt)
        try:
            response = await client.chat.completions.create(
                **options,
                max_completion_tokens=cap,
                response_format=fmt,
                messages=messages,
            )
        except BadRequestError as exc:
            if exc.code != "json_validate_failed":
                raise
            budget.tokens = None
        else:
            used = getattr(getattr(response, "usage", None), "total_tokens", None)
            if type(used) is int and used > 0:
                budget.prompt_tokens += getattr(response.usage, "prompt_tokens", 0) or 0
                budget.completion_tokens += (
                    getattr(response.usage, "completion_tokens", 0) or 0
                )
                budget.charged = before + used
                if budget.tokens is not None:
                    budget.tokens += used
                if budget.charged > budget.max_tokens:
                    raise Exhausted("tokens")
            else:
                budget.tokens = None
            try:
                choice = response.choices[0]
                if choice.finish_reason == "length":
                    budget.truncated += 1
                if choice.finish_reason == "stop":
                    return model.model_validate_json(choice.message.content or "")
            except (ValueError, IndexError, AttributeError, TypeError, KeyError):
                pass
        if attempt < config.FORMAT_REPAIRS:
            messages.append(
                {
                    "role": "user",
                    "content": "Invalid output. Retry using the requested JSON schema. No commentary.",
                }
            )
    return None
