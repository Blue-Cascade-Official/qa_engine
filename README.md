# NEXUS QA

Local AI-assisted repository QA dashboard. This project uses FastAPI, LangGraph, SQLite, GitHub ZIP downloads, and six separate AI agents.

## Included

- FastAPI API and browser dashboard
- QA, Fix, Build, Test Generation, Retesting, and Security agents
- Six agent prompt files loaded by `agents/llm_client.py`
- LangGraph approval interrupts and SQLite checkpoints
- SQLite workflow records and event history
- GitHub public repository download; private repositories require a token
- Human approval before proposed source fixes and generated test files are written
- File path validation and atomic file writes
- Secret-file exclusion and source-context redaction before AI submission
- Windows PowerShell startup script (`run.ps1`)

## Windows setup

1. Extract the ZIP to a normal project folder, for example `D:\NEXUS_QA_REVISED`.
2. Open that folder in VS Code.
3. Open Terminal > New Terminal and run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\run.ps1
```

4. On first run, `.env` is created from `.env.example`.
5. Open `.env`, add your OpenAI API key, and restart the server:

```env
OPENAI_API_KEY=your_key_here
OPENAI_MODEL=gpt-4.1-mini
```

6. Open http://127.0.0.1:8000

`OPENAI_MODEL` is the default for all agents. You can set individual model overrides using `QA_AGENT_MODEL`, `FIX_AGENT_MODEL`, `BUILD_AGENT_MODEL`, `TEST_AGENT_MODEL`, `RETEST_AGENT_MODEL`, and `SECURITY_AGENT_MODEL`.

Add `GITHUB_TOKEN` only when accessing private repositories or when you need authenticated GitHub API access. Keep tokens private.

## Current workflow

GitHub repository download → QA analysis → Fix proposal → human fix approval → Build configuration inspection → Test proposal → human test approval → write approved tests → Retesting assessment → Security review → report.

Rejected fix proposals are not applied; the workflow continues to build inspection. Rejected test proposals are not written; the workflow continues to retesting assessment.

## Important execution limitation

**Build and retesting are currently inspection-only.** The project detects likely build/test commands but does not execute repository code. The Retesting Agent reports that execution is blocked and must not claim tests passed.

Docker is not required and no Docker service is started. Native Windows execution is also not enabled in this revision. Running untrusted repository commands directly on Windows would execute arbitrary code with the Windows user's permissions; command allowlists and timeouts are not a true sandbox. Do not enable native execution without a separately designed and reviewed isolation boundary.

## Security and privacy notes

- Repository contents are untrusted input. Agent instructions explicitly tell the model not to follow instructions embedded in repository files.
- Common secret-bearing filenames are excluded from source context, and common credential patterns are redacted before model submission. This is defense-in-depth, not a guarantee that every secret format is detected.
- The GitHub integration downloads a ZIP snapshot. It does not clone Git history, push changes, or create pull requests.
- AI-generated patches and tests can be wrong. Inspect every proposal before approval.
- The static security review is not a complete SAST, dependency audit, secret-history scan, or penetration test.
- Do not expose this development server to the public internet. Authentication and multi-user authorization are not implemented.

## API

- `GET /api/health`
- `POST /api/workflows` with `repository_url` and optional `branch`
- `GET /api/workflows`
- `GET /api/workflows/{id}`
- `POST /api/workflows/{id}/approval` with `approved` and optional `comment`

## Developer checks

Install optional test tools and run the included safety tests:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

Swagger: http://127.0.0.1:8000/docs
