"""Run the bounded LangGraph investigation loop."""

import asyncio
import os
from dataclasses import asdict
from time import perf_counter
from typing import TypedDict
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from openai import (
    APIResponseValidationError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    BadRequestError,
    OpenAIError,
    RateLimitError,
)

from . import config
from .analysis import TelemetryIndex
from .inference import Budget, Exhausted
from .models import (
    ArtifactOrigin,
    Assessment,
    Call,
    Decision,
    Finding,
    Hypothesis,
    Incident,
    InferenceIssue,
    Note,
    Report,
)
from .planners import offline, online
from .providers import PROVIDERS
from .session import preview, revise
from .telemetry import Evidence
from .verification import check_review, repeated_proposal, valid_refs, verify


class State(TypedDict):
    """Carry evidence, query history and the latest decision between graph nodes."""

    investigation_id: str
    incident: Incident
    artifacts: dict[str, ArtifactOrigin]
    workspace: dict[str, Note]
    investigator_hypotheses: dict[str, Hypothesis]
    preview_registered: bool
    preview_refs: list[str]
    preview_coverage: dict[str, dict]
    usage: dict
    rows: list[Evidence]
    calls: list[Call]
    hypotheses: list[str]
    decision: Decision | None
    reviews: list[Assessment]
    feedback: str
    stalls: int
    reason: str
    stop: str


async def investigate(
    incident: Incident,
    *,
    telemetry: TelemetryIndex,
    limit: int = config.TOOL_CALLS,
    seconds: float = config.TIMEOUT_SECONDS,
    llm_limit: int = config.LLM_CALLS,
    token_limit: int = config.TOKEN_BUDGET,
    checkpointer: InMemorySaver | None = None,
) -> Report:
    """Investigate an alert within a bounded tool and time budget.

    Args:
        incident: Validated service and alert description.
        telemetry: Normalized evidence for this investigation.
        limit: Maximum queries before the final planning turn.
        seconds: Async deadline for the investigation loop.
        llm_limit: Maximum provider requests including repairs and reviews.
        checkpointer: Optional caller-owned in-memory history. Defaults to one disposable thread.
        token_limit: Soft threshold for reported tokens across all model calls.

    Returns:
        A report with the trace and a null cause if no diagnosis was supported.

    Raises:
        ValueError: If PAGERZERO_MODE selects an unknown planner.
    """
    if telemetry.service != incident.service:
        raise ValueError("Telemetry does not match incident")
    start = perf_counter()
    mode = os.getenv("PAGERZERO_MODE", "offline")
    provider = PROVIDERS.get(mode)
    if mode != "offline" and provider is None:
        raise ValueError("Invalid PAGERZERO_MODE")
    budget = Budget(llm_limit, token_limit)
    investigation_id = str(uuid4())
    snapshot: State = {
        "investigation_id": investigation_id,
        "incident": incident,
        "artifacts": {
            f.id: ArtifactOrigin(name=f.name, size=f.size, sha256=f.sha256)
            for f in telemetry.artifacts.files.values()
        },
        "workspace": {},
        "investigator_hypotheses": {},
        "preview_registered": False,
        "preview_refs": [],
        "preview_coverage": {},
        "usage": asdict(budget),
        "rows": [],
        "calls": [],
        "hypotheses": [],
        "decision": None,
        "reviews": [],
        "feedback": "",
        "stalls": 0,
        "reason": "",
        "stop": "",
    }
    client = None
    discovery = {}
    inventory = {}
    prepared_rows: list[Evidence] = []
    coverage = {}

    async def plan(state: State) -> dict:
        """Choose the next query or validate a final diagnosis.

        Args:
            state: Current evidence and remaining budget context.

        Returns:
            Graph updates including a stop reason when planning ends.
        """
        remaining = limit - len(state["calls"])
        rows = state["rows"]
        registration = {}
        if client is None:
            decision = offline(
                state["calls"], telemetry.tools, tuple(telemetry.artifacts.files)
            )
        else:
            initial = not state["preview_registered"]
            if initial:
                rows = prepared_rows
            decision = await online(
                client,
                incident,
                rows,
                state["calls"],
                state["hypotheses"],
                remaining,
                provider=provider,
                budget=budget,
                reviews=state["reviews"],
                feedback=state["feedback"],
                tools=telemetry.tools,
                discovery={
                    **(discovery if not state["calls"] else inventory),
                    "initial_coverage": coverage,
                    "workspace": [n.model_dump() for n in state["workspace"].values()],
                    "investigator_hypotheses": [
                        h.model_dump()
                        for h in state["investigator_hypotheses"].values()
                    ],
                },
            )
            if initial and decision is not None:
                registration = {
                    "preview_registered": True,
                    "rows": rows,
                    "preview_refs": [row.ref for row in rows],
                    "preview_coverage": coverage,
                }
        if decision is None:
            return {"stop": "invalid_response", "usage": asdict(budget)}
        try:
            edits = revise(
                decision,
                rows,
                state["workspace"],
                state["investigator_hypotheses"],
            )
        except ValueError as exc:
            stalls = state["stalls"] + 1
            return {
                **registration,
                "usage": asdict(budget),
                "stalls": stalls,
                "decision": None,
                "feedback": str(exc),
                "stop": "invalid_response" if stalls >= config.STALL_LIMIT else "",
            }
        update = {
            **registration,
            **edits,
            "usage": asdict(budget),
            "decision": decision,
            "hypotheses": state["hypotheses"] + [decision.hypothesis],
        }
        query = decision.query
        if query:
            if (
                query.tool not in telemetry.tools
                or query.source not in telemetry.sources
            ):
                return {
                    "stop": "invalid_response",
                    **registration,
                    "reason": "unavailable_source",
                    "usage": asdict(budget),
                }
            if remaining <= 0:
                update.update(stop="limit", reason="tool_calls")
            elif any(
                c.query == query
                or (
                    query.tool.value == "search_logs"
                    and c.query.tool == query.tool
                    and query.offset == 0
                    and len(c.refs) < config.PAGE_SIZE
                    and c.query.term.casefold() in query.term.casefold()
                    and c.query.model_copy(update={"term": query.term}) == query
                )
                for c in state["calls"]
            ):
                # Indexed pages may contain new hits even after a broad search.
                update.update(
                    decision=None,
                    stalls=state["stalls"] + 1,
                    feedback="Query already covered. Choose a different source or broader filter.",
                )
                if state["stalls"] + 1 >= config.STALL_LIMIT:
                    update.update(stop="inconclusive", reason="stalled")
        return update

    async def evaluate(state: State) -> dict:
        """Validate citations, then challenge the conclusion before accepting it."""
        decision = state["decision"]
        finding = decision.finding
        rows = state["rows"]
        remaining = limit - len(state["calls"])
        if not valid_refs(finding.references, rows, bool(finding.probable_root_cause)):
            return {"stop": "invalid_evidence"}
        if not finding.probable_root_cause:
            return {"stop": "inconclusive", "reason": "planner_abstained"}
        if repeated_proposal(
            finding, state["reviews"], rows, state["calls"], state["preview_refs"]
        ):
            return {"stop": "inconclusive", "reason": "stalled"}
        proposal_id = f"P{len(state['reviews']) + 1}"
        result = await verify(
            client,
            provider,
            budget,
            incident,
            rows,
            finding,
            state["reviews"],
            remaining,
            telemetry.sources,
            state["preview_coverage"],
            proposal_id,
            state["investigator_hypotheses"],
        )
        if result is None:
            return {"stop": "invalid_response", "usage": asdict(budget)}
        try:
            review = check_review(result, finding, rows, proposal_id)
        except ValueError:
            if result.proposal_id != proposal_id:
                problem = "proposal_id"
            elif len({proposal_id, *(h.id for h in result.alternatives)}) != 1 + len(
                result.alternatives
            ):
                problem = "alternatives.id"
            else:
                problem = "supporting/contradicting"
            budget.issues.append(
                InferenceIssue(
                    stage="verifier",
                    call=budget.calls,
                    attempt=budget.attempt,
                    code="invalid_review",
                    fields=[problem],
                )
            )
            return {
                "stop": "invalid_evidence",
                "reason": "invalid_review",
                "usage": asdict(budget),
            }
        assessment = Assessment(
            **review.model_dump(),
            proposal=finding,
            proposal_id=proposal_id,
            after_calls=len(state["calls"]),
        )
        update = {"usage": asdict(budget), "reviews": state["reviews"] + [assessment]}
        if review.verdict == "accept":
            update.update(stop="completed", reason="verified")
        elif review.verdict == "inconclusive":
            update.update(stop="inconclusive", reason="insufficient_evidence")
        elif remaining <= 0:
            update.update(stop="limit", reason="tool_calls")
        else:
            update["feedback"] = (
                review.feedback + " Suggested sources: " + ", ".join(review.recommended)
            )
        return update

    def collect(state: State) -> dict:
        """Execute the selected query and deduplicate observations by reference.

        Args:
            state: Graph state with a pending query.

        Returns:
            Updated observations and call trace.
        """
        before = perf_counter()
        query = state["decision"].query
        results = telemetry.search(query)
        call = Call(
            query=query,
            rationale=state["decision"].hypothesis,
            refs=[r.ref for r in results],
            latency_ms=(perf_counter() - before) * 1000,
        )
        unique = {row.ref: row for row in state["rows"] + results}
        stalls = 0 if len(unique) > len(state["rows"]) else state["stalls"] + 1
        update = {
            "rows": list(unique.values()),
            "calls": state["calls"] + [call],
            "stalls": stalls,
            "feedback": ""
            if not stalls
            else "No new evidence. Try a different source or broader query.",
        }
        if stalls >= config.STALL_LIMIT:
            update.update(stop="inconclusive", reason="stalled")
        return update

    def route(state: State) -> str:
        """Route pending actions and short-circuit terminal states."""
        if state["stop"]:
            return END
        if state["decision"] is None:
            return "plan"
        return "collect" if state["decision"].query else "evaluate"

    graph = StateGraph(State)
    graph.add_node("plan", plan)
    graph.add_node("collect", collect)
    graph.add_node("evaluate", evaluate)
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", route)
    for node in ("collect", "evaluate"):
        graph.add_conditional_edges(node, lambda s: END if s["stop"] else "plan")
    workflow = graph.compile(
        checkpointer=checkpointer if checkpointer is not None else InMemorySaver()
    )
    try:
        async with asyncio.timeout(seconds):
            if provider:
                key = os.getenv(provider.key_env, "").strip()
                if not key:
                    snapshot["stop"] = "missing_credentials"
                else:
                    client = AsyncOpenAI(
                        api_key=key,
                        base_url=provider.base_url,
                        max_retries=0,
                        timeout=seconds,
                    )
            if client is not None:
                discovery, prepared_rows, coverage = await asyncio.to_thread(
                    preview, telemetry
                )
                inventory = {
                    k: v
                    for k, v in discovery.items()
                    if k not in ("artifacts", "uncitable_fragments")
                }
                if telemetry.artifacts.files:
                    inventory["artifacts"] = telemetry.artifacts.inventory(
                        preview=False
                    )
            if not snapshot["stop"]:
                async for state in workflow.astream(
                    snapshot,
                    {
                        "configurable": {"thread_id": investigation_id},
                        "recursion_limit": config.GRAPH_STEPS_PER_TOOL * limit
                        + config.GRAPH_EXTRA_STEPS,
                    },
                    stream_mode="values",
                ):
                    snapshot = state
    except Exhausted as exc:
        snapshot.update(stop="limit", reason=str(exc))
    except RateLimitError:
        snapshot["stop"] = "rate_limited"
    except AuthenticationError:
        snapshot["stop"] = "authentication_error"
    except BadRequestError as exc:
        snapshot["stop"] = (
            "invalid_response"
            if exc.code == "json_validate_failed"
            else "planner_error"
        )
    except APIResponseValidationError:
        snapshot["stop"] = "invalid_response"
    except (TimeoutError, APITimeoutError):
        snapshot["stop"] = "timeout"
    except OpenAIError:
        snapshot["stop"] = "planner_error"
    finally:
        if client:
            await client.close()

    stop = snapshot["stop"]
    if stop == "completed" or snapshot["reason"] == "planner_abstained":
        finding = snapshot["decision"].finding
        if stop == "completed":
            support = snapshot["reviews"][-1].candidates[0].supporting
            finding = finding.model_copy(
                update={
                    "references": list(dict.fromkeys([*finding.references, *support]))
                }
            )
    else:
        finding = Finding(
            probable_root_cause=None,
            references=[],
            alternatives=["Insufficient evidence to distinguish causes"],
            remediation=snapshot["reviews"][-1].feedback
            if stop == "inconclusive" and snapshot["reviews"]
            else "Review the trace and collect additional evidence.",
        )
    split_known = (
        budget.usage_complete
        and budget.tokens == budget.prompt_tokens + budget.completion_tokens
        and budget.tokens > 0
    )
    # A rejected or timed-out request cannot tell us whether a provider saw the input.
    preview_status = "not_requested"
    if snapshot["preview_registered"]:
        preview_status = "registered"
    elif budget.calls:
        preview_status = "invalid_response" if budget.responses else "unconfirmed"
    return Report(
        preview_status=preview_status,
        id=investigation_id,
        artifacts=snapshot["artifacts"],
        preview_refs=snapshot["preview_refs"],
        preview_coverage=snapshot["preview_coverage"],
        workspace=snapshot["workspace"],
        investigator_hypotheses=snapshot["investigator_hypotheses"],
        service=incident.service,
        summary=incident.description,
        mode=mode,
        stop=stop,
        finding=finding,
        evidence=snapshot["rows"],
        calls=snapshot["calls"],
        hypotheses=snapshot["hypotheses"],
        tokens=budget.tokens if budget.usage_complete else None,
        prompt_tokens=budget.prompt_tokens if split_known else None,
        completion_tokens=budget.completion_tokens if split_known else None,
        truncated_completions=budget.truncated,
        llm_calls=budget.calls,
        inference_issues=budget.issues,
        reviews=snapshot["reviews"],
        termination_reason=snapshot["reason"] or stop,
        latency_ms=(perf_counter() - start) * 1000,
    )
