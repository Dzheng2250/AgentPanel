# Repository Guidelines

## Project Structure & Module Organization

EditBoard is a local-first agent collaboration panel. The FastAPI backend lives in `backend/src/agent_panel/`; routes are under `api/`, persistence under `db/`, runtime integrations under `backends/`, and coordination logic under `agents/` and `orchestration/`. Prompt templates are Markdown files in `prompts/templates/`. The React/Vite frontend is in `frontend/src/`, organized into `pages/`, `components/`, `hooks/`, `stores/`, `lib/`, and `styles/`. Architecture and API references belong in `docs/`; runnable examples belong in `examples/`. Runtime databases and logs are generated under `backend/data/` and must not be committed.

## Build, Test, and Development Commands

- `cd backend && uv sync` installs Python 3.11+ dependencies, including development tools.
- `cd backend && uv run python -m agent_panel.main` starts the API at `http://127.0.0.1:8765`.
- `cd backend && uv run ruff check src/` checks Python style and imports.
- `cd backend && uv run mypy src/` performs static type checking.
- `cd backend && uv run pytest` runs the backend test suite.
- `cd frontend && npm install` installs frontend dependencies from `package-lock.json`.
- `cd frontend && npm run dev` starts Vite at `http://localhost:5173`.
- `cd frontend && npm run lint` runs TypeScript checking; `npm run build` type-checks and creates the production bundle.

## Coding Style & Naming Conventions

Use four spaces in Python, type annotations for public interfaces, and Ruff’s 100-column configuration. Name Python modules and functions `snake_case`, classes `PascalCase`, and constants `UPPER_SNAKE_CASE`. In TypeScript, use two spaces, `PascalCase` for components and type declarations, `camelCase` for functions, and `useX` for hooks or Zustand stores. Keep API/WS access in `frontend/src/lib/`, not inside view components.

## Testing Guidelines

Pytest and `pytest-asyncio` are configured with automatic async mode and discover tests from `backend/tests/`. Add focused files named `test_<feature>.py`, covering success, failure, and async persistence or routing behavior. The frontend currently has no test runner; at minimum, run `npm run lint` and `npm run build` for UI changes and document manual verification in the PR.

## Commit & Pull Request Guidelines

History uses concise imperative subjects, commonly `fix: ...`, `docs: ...`, or milestone/version prefixes such as `M46:` and `v0.3.1:`. Follow that pattern and keep each commit scoped to one logical change. PRs should explain behavior and rationale, list verification commands, link relevant issues, call out schema or configuration changes, and include screenshots for visible UI updates.

## Configuration & Security

Copy `backend/.env.example` to `.env` for local overrides. Never commit tokens, personal Claude settings, SQLite files, or logs. Keep CORS origins and cost limits explicit when changing deployment settings.
