"""Tunable PagerZero limits. Edit here and restart the process.

There is no attachment-count or source-file byte cap. Preview sizes bound
what goes into model requests. Retrieval operates on the full snapshots.
"""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class TokenLimits(BaseModel):
    """Soft investigation threshold and per-request output cap."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    token_budget: int = Field(ge=0)
    completion_tokens: int = Field(gt=0)


_limits = TokenLimits.model_validate_json(
    Path(__file__).with_name("config.json").read_bytes()
)
TOKEN_BUDGET = _limits.token_budget
COMPLETION_TOKENS = _limits.completion_tokens

# Shared investigation budgets (also overridable per investigate() call).
TOOL_CALLS = 6
TIMEOUT_SECONDS = 30
LLM_CALLS = 12
FORMAT_REPAIRS = 1
STALL_LIMIT = 2
GRAPH_STEPS_PER_TOOL = 5
GRAPH_EXTRA_STEPS = 10
QWEN_EFFORT = "none"  # PAGERZERO_REASONING_EFFORT overrides this.

# Initial context. PAGERZERO_INVENTORY_BYTES overrides INVENTORY_BYTES.
INVENTORY_BYTES = 6_000
MIN_INVENTORY_BYTES = 512
DISCOVERY_BYTES = 8_000  # Target when trimming mapped record examples.
DISCOVERY_KEY_BYTES = 700
DISCOVERY_PAGE_SIZE = 50
FILENAME_PREVIEW = 64
FIELD_PREVIEW = 60
SAMPLE_FIELDS = 16
CSV_SAMPLE_COLUMNS = 10
JSON_INSPECTION_BYTES = 1_000_000  # Larger JSON is sampled as lines.
READ_BUFFER = 65_536
SAMPLE_ROWS = 5
SAMPLE_CHARS = 180
# Row count, character width, field count as space gets tighter.
PREVIEW_STEPS = (
    (SAMPLE_ROWS, SAMPLE_CHARS, SAMPLE_FIELDS),
    (2, 120, 6),
    (1, 90, 3),
    (1, 45, 3),
    (1, 20, 3),
    (0, 0, 1),
)
MAPPED_PREVIEW_STEPS = (2, 1, 0)

# Combined serialized size of investigator notes and active hypotheses.
WORKSPACE_BYTES = 8_000

# Tools. Changing PAGE_CHARS changes chunk boundaries for new investigations.
PAGE_CHARS = 400
PAGE_SIZE = 5
LOG_NEIGHBORS = 2
MAX_OFFSET = 2**31 - 1

# Validation and review.
FILENAME_CHARS = 255
SERVICE_CHARS = 128
TERM_CHARS = 160
SEVERITY_CHARS = 32
LEGACY_FILTER_CHARS = 80
TEXT_CHARS = 1_000
MIN_HYPOTHESES = 2
MAX_HYPOTHESES = 4
MIN_SOURCES = 2
FEEDBACK_WORDS = 30
FEEDBACK_CHARS = 300
