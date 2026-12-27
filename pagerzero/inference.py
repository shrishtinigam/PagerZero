"""Share structured inference and a single request budget across graph nodes."""

import json
from dataclasses import dataclass

from openai import AsyncOpenAI, BadRequestError
from pydantic import BaseModel

from .providers import Provider, completion_options


class Exhausted(Exception):
    """The next request would exceed an investigation budget."""


@dataclass
class Budget:
    """Count every SDK attempt, including repairs and evaluator turns."""

    max_calls: int = 12
    max_tokens: int = 24000
    calls: int = 0
    tokens: int | None = 0
    charged: int = 0

    def reserve(self, messages: list, fmt: dict) -> int:
        """Reserve a conservative input allowance and cap completion size."""
        if self.calls >= self.max_calls:
            raise Exhausted("llm_calls")
        # Provider tokenizers differ. Reserve one token per serialized UTF-8
        # byte plus framing, then settle against provider-reported usage.
        size = len(json.dumps([messages, fmt], ensure_ascii=False).encode()) + 128
        cap = min(700, self.max_tokens - self.charged - size)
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
    """Request one validated object with at most one format repair."""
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
        {"role": "user", "content": json.dumps(context)},
    ]
    for attempt in range(2):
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
                budget.charged = before + used
                if budget.tokens is not None:
                    budget.tokens += used
                if budget.charged > budget.max_tokens:
                    raise Exhausted("tokens")
            else:
                budget.tokens = None
            try:
                choice = response.choices[0]
                if choice.finish_reason == "stop":
                    return model.model_validate_json(choice.message.content or "")
            except (ValueError, IndexError, AttributeError, TypeError, KeyError):
                pass
        if not attempt:
            messages.append(
                {
                    "role": "user",
                    "content": "Invalid output. Retry using the requested JSON schema. No commentary.",
                }
            )
    return None
