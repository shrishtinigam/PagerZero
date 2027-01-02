"""Share structured inference and a single request budget across graph nodes."""

import json
from dataclasses import dataclass

from openai import AsyncOpenAI, BadRequestError
from openai.types.completion_usage import CompletionUsage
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
    tokens: int = 0
    responses: int = 0
    usage_complete: bool = True
    usage_missing: bool = False
    prompt_tokens: int = 0
    completion_tokens: int = 0
    truncated: int = 0

    def start_call(self) -> None:
        """Check prior usage only. The crossing response is still usable."""
        if self.usage_missing:
            raise Exhausted("usage_missing")
        if self.tokens >= self.max_tokens:
            raise Exhausted("tokens")
        if self.calls >= self.max_calls:
            raise Exhausted("llm_calls")
        self.calls += 1

    def record(self, usage: CompletionUsage | None) -> None:
        """Count successful responses before parsing, including failed JSON attempts."""
        self.responses += 1
        prompt = getattr(usage, "prompt_tokens", None)
        output = getattr(usage, "completion_tokens", None)
        total = getattr(usage, "total_tokens", None)
        has_split = all(type(n) is int and n >= 0 for n in (prompt, output))
        if type(total) is not int or total <= 0:
            total = prompt + output if has_split else 0
        if not total:
            self.usage_missing = True
            self.usage_complete = False
            return
        self.tokens += total
        if has_split:
            self.prompt_tokens += prompt
            self.completion_tokens += output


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
        budget.start_call()
        try:
            response = await client.chat.completions.create(
                **options,
                max_completion_tokens=config.COMPLETION_TOKENS,
                response_format=fmt,
                messages=messages,
            )
        except BadRequestError as exc:
            if exc.code != "json_validate_failed":
                raise
            # A rejected request has no completion usage. Allow the bounded
            # schema repair but do not publish a partial total as exact.
            budget.usage_complete = False
        else:
            budget.record(getattr(response, "usage", None))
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
