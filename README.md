# QA ENGINE

A human-gated AI QA workflow for GitHub repositories. FastAPI + vanilla JS + LangGraph. Repository execution is delegated to short-lived Docker containers; source is cloned into a private workspace and the original remote is never modified.

## What is implemented
- Five separate agent classes, prompts, model settings, and responsibilities (QA, fix planning, building, retesting, security).
- LangGraph workflow with conditional no-fix routing, interrupt-based human approval, and a bounded repair loop (max 3 attempts).
- Per-fix approve/reject decisions; only approved patch hunks are applied.
- FastAPI endpoints, SSE event stream, persisted workflow/event/report/approval records.
- Vanilla HTML/CSS/JS dashboard, workflow stages, logs, findings, approvals, diffs, JSON/HTML report downloads.
- Docker execution wrapper with network disabled, read-only root filesystem, dropped capabilities, resource limits, no API keys passed to the container.
- Pytest/Bandit/Semgrep/pip-audit/Gitleaks adapters (tools are detected and reported unavailable if not installed in the isolated image).


The app creates its SQLAlchemy tables on startup. . The LangGraph module exposes a checkpoint-ready graph factory; the current service workflow persists its state transitions in the application tables rather than wiring a LangGraph checkpointer into the runtime.

## Workflow
Submit a public GitHub URL. The service clones it to a generated workspace. QA analysis runs safe static discovery and executes repository tests inside Docker. If no tests are collected before and after Python fixes, QA ENGINE generates temporary per-finding pytest regression tests, runs them in the isolated Docker runner, and removes them afterward. A fix is verified only when its relevant tests pass. Fix planning creates a JSON list of candidate patches. The graph pauses at an approval interrupt. Approve/reject each fix in the dashboard; resume the graph. Building applies only approved patches to a generated local branch/worktree. Retesting runs again, then security tools scan the workspace. No push action exists.

## Security notes / deployment hardening
The API is intentionally unauthenticated and publicly reachable when started with the included `run.ps1`, which binds Uvicorn to all interfaces on port 8000. Anyone who can reach the service can submit workflows, causing public repository clones and AI/compute resource use. Docker socket access is highly privileged; isolate the runner host and never mount the host Docker socket into untrusted containers. Public repository cloning occurs in the API worker; use an egress-controlled clone service for hostile environments. Add rate limits, quotas, and workspace cleanup before production. Docker sandbox disables network for test execution; dependency installation is not performed automatically. The `qa-engine-runner:latest` image is the default test image and includes pytest; tool binaries can be baked into a custom `DOCKER_IMAGE`. Never mount secrets into the container.

## API
- `POST /api/workflows` `{ "repository_url": "https://github.com/owner/repo" }`
- `GET /api/workflows/{id}`
- `GET /api/workflows/{id}/events` (SSE)
- `GET /api/workflows/{id}/report`
- `GET /api/workflows/{id}/diffs`
- `POST /api/workflows/{id}/approvals` `{ "decisions": [{"fix_id":"...", "approved":true}] }`
- `POST /api/workflows/{id}/resume`

The API has no API-token or per-workflow-token configuration. All endpoints are available without authentication to network clients that can reach the service. Private GitHub repositories still require `GITHUB_TOKEN` for cloning.


