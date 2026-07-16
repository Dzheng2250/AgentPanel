# A2A Control Plane Development Guide

## Runtime Flow

`TaskCreate` atomically creates a `TaskWorkflow`, Coordinator `AgentRun`,
`ContextSnapshot`, `DispatchDecision`, and pending `WakeRequest`. The background
Dispatcher leases one request per `SessionBinding`, opens or restores the Provider
Session, builds the bounded context, and runs one turn.

Every turn must call the provider-neutral `submit_turn_result` RuntimeTool. Claude
Code exposes it as the in-process MCP tool
`mcp__editboard__submit_turn_result`. The handler injects trusted task, run,
request, binding, profile, and state-version identity; model-supplied identity is
never accepted.

## Local Database

Fresh installations can initialize explicitly with
`cd backend && uv run python -m agent_panel.cli init`, or simply start the
backend: application startup runs the same idempotent `create_all()` and seed
flow. The project still has no general migration framework for arbitrary old
prototype schemas; back up and rebuild an obsolete development database when a
release note explicitly requires it. Claude's local JSONL history is not deleted.

## TDD Workflow

Run focused tests while changing a layer:

```powershell
cd backend
uv run pytest tests/test_control_plane_domain.py
uv run pytest tests/test_control_plane_service.py
uv run pytest tests/test_claude_runtime_tool.py
uv run pytest tests/test_control_plane_api.py
```

Then run:

```powershell
uv run ruff check src/ tests/
uv run mypy src/agent_panel/control_plane
uv run pytest
```

Frontend verification uses `npm run lint` and `npm run build`.

## Failure Diagnosis

- `protocol.invalid`: the Session ended twice without an accepted submission.
- `dead_letter`: Provider delivery exhausted `max_attempts`.
- `workflow.stalled`: a requested target was unavailable.
- expired `leased/running` requests return to `pending` at Dispatcher startup.

Use the Task page's **A2A Control Plane** panel to inspect Runs, Requests,
structured outputs, errors and artifacts. Retry reuses a request; Replay creates
a new request with a distinct dedupe key.

## Live Claude Check

Use a disposable database/data directory and include a UTC timestamp and run ID
in the Task. Verify that the Claude Session uses ordinary built-in tools, calls
`submit_turn_result`, and creates one `session_outputs` row. The fixed Provider
smoke test remains separate because it deliberately bypasses the project
database.
