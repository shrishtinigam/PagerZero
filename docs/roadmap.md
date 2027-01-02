# PagerZero development roadmap

[Current architecture](architecture.md) · [Open issues and experiments](future-work.md) · [Measured results](investigation.md) · [Changelog](../changelog.md)

**Goal.** Given an alert and the evidence available to an operator, investigate the trigger, show what supports the diagnosis and explain what remains unknown. Work with static files first. A caller may have service telemetry, a vendor email or a deployment record without access to application code.

The phases describe dependencies. They can span multiple pull requests. The [session contract](architecture.md#session-contract) covers in-memory continuity. Durable recovery remains a separate decision.

| Phase | Question | Status |
|---|---|---|
| 1. Data | What information exists and how can we access it? | First iteration shipped in [#6](https://github.com/shrishtinigam/PagerZero/pull/6) |
| 2. Investigation session | What has this investigation seen, tried and spent? | In-memory sessions and direct citations in [#7](https://github.com/shrishtinigam/PagerZero/pull/7) |
| 3. Tools | What operations can the investigator perform? | Read-only tools exist, redesign pending |
| 4. Context | What should the next model call see? | Explicit context exists, strategies untested |
| 5. Investigation loop | What should we do next and when is the evidence sufficient? | Planner and verifier exist, policy redesign pending |
| 6. Evaluation | Which changes improved diagnosis, reliability and cost? | Baselines exist, controlled comparison pending |

## 1. Data layer

Preserve originals, discover formats and schemas, assign source identifiers and expose bounded previews with access to complete records. Keep benchmark-specific mapping outside application code. A file's format determines how we read it. The investigator decides what it means.

**Regression checks.** Exercise synthetic submissions, arbitrary text, nested JSON, malformed tables, PDFs, large inputs and the local RCAEval case offline. Check original-field preservation, scoped discovery, stable references and cleanup. Track [storage and format limitations](future-work.md#files-and-retention).

## 2. Investigation session and persistence

A session represents one investigation across model calls. The agent makes decisions using that session. The two can evolve separately.

| Proposed session responsibility | What to retain |
|---|---|
| Identity and input | Investigation ID allocated at start, incident metadata, source references, checksums and applicable time range |
| Observations | Evidence IDs, exact exposed excerpts, source locations, preview or tool origin, completeness and coverage |
| Work already done | Queries and arguments, result references, concise decisions, review feedback, errors and the next step |
| Open questions | Competing hypotheses, supporting and conflicting references, unresolved checks and rejected explanations |
| Execution | Provider usage, remaining limits, elapsed time, retries, stalls, status and termination reason |

### First increment in PR #7

1. Consolidate per-investigation state around the existing graph. Keep one authoritative copy of each observation. A session should work without a provider-managed chat history.
2. Register complete records actually shown in the final bounded preview. Resolve them to the same original locations used by tools. Keep metadata, truncated fragments, omitted rows and out-of-window records ineligible for direct citations. For files, map fully exposed text to stable page references.
3. Record how much of each source was visible. A complete sampled row can support a claim about that row. A sample alone cannot establish a population count, rate or first occurrence.
4. Preserve evidence and outstanding questions across turns without duplicating preview text in the prompt. Keep the existing verification and budget checks. Track the [forced opening policy](future-work.md#investigation-behavior-and-experiments) separately so its effect can be measured.

**Example.** In the auth case, the signer change and the token rejection are observations. A stale validator cache is a hypothesis until evidence supports it. The session must preserve this distinction after another tool call or a rejected proposal.

**Acceptance checks in [session tests](../tests/test_session.py) and [investigation tests](../tests/test_investigation.py).** Trace a preview citation back to the exact input. Reject hidden, invented and cross-session references. Reading the same record again must not create independent support. Preserve conflicting evidence and budget counters across turns. Verify that old reports still load. Test with mocked model calls before any live comparison.

### Durable recovery decision

Start with in-memory continuity and disposable benchmark files. Evaluate a LangGraph SQLite checkpointer once the state contract is clear. Store references to large inputs and intermediate results outside the checkpoint payload. Never store API keys in session state.

A durable checkpoint alone cannot reopen a deleted source. Decide whether recovery requires verified resubmission or explicit retention of snapshots and derived results. Define expiry, cleanup, version compatibility and how to handle a provider request interrupted before its usage was recorded.

**Recovery checks before claiming resume support.** Interrupt between steps, restore in a fresh process, check source identity and continue without repeating completed work or resetting budgets. Refuse missing or changed inputs with a clear explanation. Verify isolation and cleanup after success, failure and cancellation.

## 3. Tool architecture

Group reusable operations by purpose. Candidate groups are file inspection, descriptive statistics, exact search and computation. Share typed arguments, descriptions and availability checks through a small registry where useful. Avoid one function per diagnosis.

**Acceptance checks.** The same operation works on unfamiliar inputs with compatible representations. Test query formulation separately from execution correctness. Keep common counts and comparisons exact. Design read-only isolation and resource limits before exposing generated SQL. Defer arbitrary Python execution, delegated inference and retrieval until each has a measured use case.

## 4. Context engineering

Build each request from the session under a context budget. Keep available sources discoverable, preserve evidence references and surface unresolved contradictions. Make earlier results retrievable after compaction.

Compare full history while it fits, structured memory with recent turns, and adaptive compaction with retrieval. Hold the model, tools, data and budgets constant. Measure lost evidence, repeated calls, missed contradictions, diagnosis quality, latency and tokens. Test prompt caching separately from session continuity.

## 5. Investigation loop and verification

Let the investigator choose a targeted query, propose a diagnosis or abstain from the first turn. Remove mandatory overview ordering and the empty-attachment exception. Keep tool availability, typed arguments, budgets, citation checks and independent review. A reviewer can request a discriminating check, challenge an alternative or reject a claim.

**Acceptance checks.** A sufficient case can finish with zero tool calls after review. A partial or contradictory case can trigger follow-up or abstention. Adding an empty file cannot change the policy. Compare premature conclusions before and after removing forced queries. Separately test whether causal support can replace the fixed two-source rule, including single-file and duplicate-export cases.

## 6. Evaluation and benchmarking

Run regression tests throughout development. Preserve [PR #5](https://github.com/shrishtinigam/PagerZero/pull/5), [PR #6](https://github.com/shrishtinigam/PagerZero/pull/6) and the redesigned agent as reference points. Historical runs with different inputs, prompts, scoring or budgets are descriptive only.

- Freeze input versions, labels, scorer, model, reasoning effort and budgets for paired comparisons. Record which evidence was visible on each turn. Report errors and variability across runs.
- Compare metadata only, bounded previews and full evidence without tools on cases that fit. Add held-out cases with misleading signals, delayed effects and insufficient evidence.
- Report trigger matches, correct abstentions, unsupported claims, premature diagnoses, tool and model calls, latency, tokens and cost per correct result. Audit citations alongside keyword scores.
- Keep RCAEval preparation offline until a live run is explicitly approved. Keep benchmark labels and revealing paths out of investigator inputs.

## Keeping this plan current

Before a PR, identify the phase, open issue and acceptance checks. At review, update [architecture](architecture.md) for shipped behavior, move unresolved questions to [future work](future-work.md), link measured results and record user-visible or breaking changes in the changelog. Mark a phase complete only when its checks have evidence. Record changes in direction and their reasons here.
