"""Share structured inference and a single request budget across graph nodes."""

import json
import re
from dataclasses import dataclass, field

from openai import AsyncOpenAI, BadRequestError
from openai.types.completion_usage import CompletionUsage
from pydantic import BaseModel, ValidationError

from . import config
from .models import Decision, InferenceIssue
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
    attempt: int = 0
    issues: list[InferenceIssue] = field(default_factory=list)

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


def _fields(error: ValidationError, schema: dict) -> list[str]:
    """Never expose input values, arbitrary keys or exception messages."""
    allowed = set(schema["properties"])
    for definition in schema.get("$defs", {}).values():
        allowed.update(definition.get("properties", {}))
    result = []
    for issue in error.errors(
        include_input=False, include_context=False, include_url=False
    ):
        path = ".".join(
            str(key) if isinstance(key, int) or key in allowed else "*"
            for key in issue["loc"]
        )
        result.append(f"{path or 'response'} ({issue['type']})")
    return list(dict.fromkeys(result))


def _provider_fields(body: object, model: type[BaseModel], schema: dict) -> list[str]:
    """Inspect a rejected generation in memory when the provider supplies one."""
    if not isinstance(body, dict):
        return []
    raw = body.get("failed_generation")
    if isinstance(raw, str):
        try:
            model.model_validate_json(raw)
        except ValidationError as exc:
            return _fields(exc, schema)
        # The strict API schema also constrains fields that have local defaults.
        value = json.loads(raw)
        missing = [f"{k} (missing)" for k in schema["required"] if k not in value]
        if missing:
            return missing
        query = value.get("query")
        if query:
            for variant in schema["properties"]["query"].get("anyOf", []):
                props = variant.get("properties", {})
                if query.get("tool") in props.get("tool", {}).get("enum", []):
                    return [f"query.{k} (missing)" for k in props if k not in query] + [
                        f"query.{k} (unused)" for k in query if k not in props
                    ]
    # Some errors contain paths only. Keep allowlisted field names, never provider prose.
    message = str(body.get("message", ""))
    return [
        name
        for name in schema["properties"]
        if re.search(r"[./]" + re.escape(name) + r"\b", message)
    ]


_VERIFIER_REPAIRS = {
    "missing_gap": "What material question prevents acceptance? Put it in primary.questions or reassess the verdict against the evidence.",
    "conflicting_accept": "Acceptance requires support, no competing supported cause and no unresolved primary questions or contradictions. Reassess without discarding objections.",
    "source_conflict": "Recommend available sources only for investigate. Use [] for accept or inconclusive.",
    "duplicate_candidate_id": "Keep proposal_id unchanged. Assign each alternative a unique ID distinct from proposal_id.",
    "conflicting_citation": "For each claim, do not cite the same reference in both supporting and contradicting. Preserve material objections as questions.",
    "unknown_citation": "Copy only exact citable references from observations. If support is missing, state the evidence gap.",
}


def _repair(issue: InferenceIssue) -> str:
    detail = ", ".join(issue.fields) or issue.code
    if issue.stage == "planner":
        action = (
            "Set exactly one of query or finding to an object and the other to null. "
            "Use only the selected tool's required keys. Use null for notes and hypothesis_updates."
        )
    else:
        action = (
            "Copy proposal_id exactly. Assess primary without status, id or claim. "
            "Use distinct alternative IDs and only supplied evidence refs."
        )
        action = _VERIFIER_REPAIRS.get(issue.code, action)
    return f"Retry. Correct {detail}. {action} Return one concise JSON object with all required fields."


async def complete[T: BaseModel](
    client: AsyncOpenAI,
    provider: Provider,
    budget: Budget,
    model: type[T],
    prompt: str,
    context: dict,
    schema: dict,
    *,
    validation_context: dict | None = None,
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
    stage = "planner" if model is Decision else "verifier"
    previous = None
    for attempt in range(config.FORMAT_REPAIRS + 1):
        budget.start_call()
        budget.attempt = attempt + 1
        if previous:
            previous.outcome = "retried"
        fields = []
        try:
            response = await client.chat.completions.create(
                **options,
                max_completion_tokens=config.COMPLETION_TOKENS,
                response_format=fmt,
                messages=messages,
            )
        except BadRequestError as exc:
            code = (
                "json_validate_failed"
                if exc.code == "json_validate_failed"
                else "bad_request"
            )
            if code == "json_validate_failed":
                budget.usage_complete = False
                fields = _provider_fields(exc.body, model, schema)
            else:
                budget.issues.append(
                    InferenceIssue(
                        stage=stage,
                        call=budget.calls,
                        attempt=attempt + 1,
                        code=code,
                        fields=[],
                    )
                )
                raise
        else:
            budget.record(getattr(response, "usage", None))
            choice = response.choices[0] if response.choices else None
            if choice is None or getattr(choice, "message", None) is None:
                code = "empty_choices"
            elif choice.finish_reason == "length":
                budget.truncated += 1
                code = "length"
            elif choice.finish_reason != "stop":
                code = "unexpected_finish"
            else:
                try:
                    result = model.model_validate_json(
                        getattr(choice.message, "content", None) or "",
                        context=validation_context,
                    )
                except ValidationError as exc:
                    kind = exc.errors(include_input=False)[0]["type"]
                    code = kind if kind in _VERIFIER_REPAIRS else "validation_error"
                    fields = _fields(exc, schema)
                else:
                    if previous:
                        previous.outcome = "recovered"
                    return result
        previous = InferenceIssue(
            stage=stage,
            call=budget.calls,
            attempt=attempt + 1,
            code=code,
            fields=fields,
        )
        budget.issues.append(previous)
        if attempt < config.FORMAT_REPAIRS:
            messages.append({"role": "user", "content": _repair(previous)})
    return None
