"""Tunable policy constants for the A2A control plane.

Magic numbers used by the dispatcher and service live here so the values
are visible at a single source and trivially adjustable. Every constant
is referenced from a named import in the call sites; do not redefine
these literals inline.
"""

from __future__ import annotations

# --- Dispatcher runtime ------------------------------------------------------

#: How long a wake-request lease is held before the dispatcher can re-lease it.
DEFAULT_LEASE_SECONDS: int = 60

#: Sleep between empty lease_next() polls.
DEFAULT_POLL_INTERVAL: float = 0.5

#: How many recent ``protocol.invalid`` events trigger a hard pause.
PROTOCOL_LOOP_THRESHOLD: int = 3

#: Minimum seconds a provider turn is allowed to run, even if the
#: remaining deadline is smaller.
MIN_REMAINING_SECONDS: float = 1.0

#: Exponential backoff base for retry attempts (seconds = BASE ** attempt).
RETRY_BACKOFF_BASE: int = 2

#: SHA-256 hex prefix used as a stable prompt-version tag.
PROMPT_VERSION_HASH_PREFIX: int = 16

#: Visible session title truncates the task id to this many chars.
SESSION_TITLE_ID_PREFIX: int = 8


# --- Service / snapshot policy -----------------------------------------------

#: Default wake-request deadline (minutes) when none is provided.
DEFAULT_DEADLINE_MINUTES: int = 15

#: Maximum number of conversation-history messages included in a
#: coordinator's context snapshot.
COORDINATOR_HISTORY_LIMIT: int = 10

#: Maximum task-description length repeated as the authoritative anchor on
#: continuation turns. Full text is included when a session is bootstrapped.
COORDINATOR_TASK_ANCHOR_MAX_CHARS: int = 400

#: Maximum per-member collaboration brief repeated on continuation turns.
#: The full roster is included when a session is bootstrapped.
COORDINATOR_MEMBER_ANCHOR_MAX_CHARS: int = 160

#: Maximum length of a profile's collaboration_brief (truncated to fit
#: the snapshot envelope).
COLLAB_BRIEF_MAX_CHARS: int = 500

#: How many duplicate (logical_from, logical_to, content) tuples in a
#: task must be seen before the dispatcher pauses for user input.
DUPLICATE_ROUTING_THRESHOLD: int = 2


# --- Tool contract version ---------------------------------------------------

#: Bump when the submit_turn_result schema changes; the dispatcher hashes
#: the role's system_prompt with this string to decide whether the
#: provider session must be recreated.
TOOL_CONTRACT_VERSION: str = "submit-turn-result-v8"
