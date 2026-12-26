"""Run the bounded LangGraph investigation loop."""

import asyncio
import os
from time import perf_counter
from typing import TypedDict
from uuid import uuid4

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

from .models import Call, Decision, Finding, Incident, Report
from .planners import offline, online
from .providers import PROVIDERS
from .sandbox import Evidence, search


class State(TypedDict):
    """Carry evidence, query history and the latest decision between graph nodes."""

    rows: list[Evidence]
    calls: list[Call]
    hypotheses: list[str]
    decision: Decision | None
    tokens: int | None
    stop: str


async def investigate(
    incident: Incident, *, limit: int = 6, seconds: float = 30
) -> Report:
    """Investigate an alert within a bounded tool and time budget.

    Args:
        incident: Validated service and alert description.
        limit: Maximum queries before the final planning turn.
        seconds: Async deadline for the investigation loop.

    Returns:
        A report with the trace and a null cause if no diagnosis was supported.

    Raises:
        ValueError: If PAGERZERO_MODE selects an unknown planner.
    """
    start = perf_counter()
    mode = os.getenv("PAGERZERO_MODE", "offline")
    provider = PROVIDERS.get(mode)
    if mode != "offline" and provider is None:
        raise ValueError("Invalid PAGERZERO_MODE")
    snapshot: State = {
        "rows": [],
        "calls": [],
        "hypotheses": [],
        "decision": None,
        "tokens": 0,
        "stop": "",
    }
    client = None

    async def plan(state: State) -> dict:
        """Choose the next query or validate a final diagnosis.

        Args:
            state: Current evidence and remaining budget context.

        Returns:
            Graph updates including a stop reason when planning ends.
        """
        tokens = state["tokens"]
        if client is None:
            decision = offline(state["rows"], state["calls"])
        else:
            decision, used = await online(
                client,
                incident,
                state["rows"],
                state["calls"],
                state["hypotheses"],
                limit - len(state["calls"]),
                provider=provider,
            )
            tokens = tokens + used if tokens is not None and used is not None else None
        if decision is None:
            return {"stop": "invalid_response", "tokens": tokens}
        update = {
            "decision": decision,
            "hypotheses": state["hypotheses"] + [decision.hypothesis],
            "tokens": tokens,
        }
        if decision.query:
            if len(state["calls"]) >= limit:
                update["stop"] = "limit"
        else:
            finding = decision.finding
            refs = set(finding.references)
            sources = {
                row.ref.split("/")[1] for row in state["rows"] if row.ref in refs
            }
            if refs.difference(row.ref for row in state["rows"]) or (
                finding.probable_root_cause and len(sources) < 2
            ):
                update["stop"] = "invalid_evidence"
            else:
                update["stop"] = (
                    "completed" if finding.probable_root_cause else "inconclusive"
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
        results = search(incident.service, query)
        call = Call(
            query=query,
            refs=[r.ref for r in results],
            latency_ms=(perf_counter() - before) * 1000,
        )
        unique = {row.ref: row for row in state["rows"] + results}
        return {"rows": list(unique.values()), "calls": state["calls"] + [call]}

    graph = StateGraph(State)
    graph.add_node("plan", plan)
    graph.add_node("collect", collect)
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", lambda s: END if s["stop"] else "collect")
    graph.add_edge("collect", "plan")
    workflow = graph.compile()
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
            if not snapshot["stop"]:
                async for state in workflow.astream(
                    snapshot, {"recursion_limit": 2 * limit + 4}, stream_mode="values"
                ):
                    snapshot = state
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
    if stop in ("completed", "inconclusive"):
        finding = snapshot["decision"].finding
    else:
        finding = Finding(
            probable_root_cause=None,
            references=[],
            alternatives=["Insufficient evidence to distinguish causes"],
            remediation="Review the trace and retry after resolving the stop condition.",
        )
    return Report(
        id=str(uuid4()),
        service=incident.service,
        summary=incident.description,
        mode=mode,
        stop=stop,
        finding=finding,
        evidence=snapshot["rows"],
        calls=snapshot["calls"],
        hypotheses=snapshot["hypotheses"],
        tokens=snapshot["tokens"],
        latency_ms=(perf_counter() - start) * 1000,
    )
