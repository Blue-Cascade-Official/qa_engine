# Implementation status and verified boundaries

Implemented in this delivery:
- FastAPI API and vanilla-JS dashboard with SSE event polling/streaming.
- PostgreSQL SQLAlchemy persistence for workflows, events, agent executions, approvals and code changes.
- Five separately prompted Groq agents with per-agent model environment variables.
- GitHub URL validation and clone to a generated local branch; no push endpoint exists.
- Docker command wrapper uses no network, read-only repo mount/rootfs, dropped Linux capabilities, resource limits and no secrets in container env.
- Human decision required for every proposed fix; all fixes must receive a decision before resume. Rejected fixes are not applied.
- Three-attempt routing policy is represented in the LangGraph routing module.
- Pytest/Bandit/Semgrep/pip-audit/Gitleaks command adapters; scanner status is surfaced rather than inferred.

Known limitations (not represented as complete):
- The runtime currently uses an async service coordinator for agent calls; the LangGraph graph factory is included as a routing/checkpoint-ready component but a PostgreSQL LangGraph checkpointer is not yet wired into the service runtime.
- The retry route is not yet connected to an automated re-planning/re-approval cycle; the current workflow performs one build/retest cycle.
- Per-fix approvals are supported, but the UI displays proposed patch text as supplied by the model; review carefully before approval.
- Runner image has pytest, Bandit, Semgrep and pip-audit; Gitleaks requires adding its binary to the image. Python project dependencies are not installed automatically in the sandbox, and execution is network-disabled.
- The base runner mount is read-only; tests that need to write should use `/tmp` or be adapted accordingly.
- No authentication, authorization, multi-tenant isolation, rate limiting, durable background task queue, webhook integration, or workspace garbage collection is included.

These boundaries are deliberate: the project does not claim those unfinished functions are working.
