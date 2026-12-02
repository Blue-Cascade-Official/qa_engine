import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import api.routes as routes
import services.workflow as workflow
from api.routes import router
from database.models import Base, Workflow


@pytest.mark.asyncio
async def test_security_results_are_stored_and_returned_by_api(
    tmp_path,
    monkeypatch,
):
    workflow_id = "security-report-test"
    scanner_results = {
        "bandit": {
            "status": "COMPLETED",
            "findings_count": 1,
            "findings": {"results": []},
            "errors": [],
            "stderr": "",
        },
        "semgrep": {
            "status": "FAILED",
            "findings_count": None,
            "findings": [],
            "errors": ["Scanner failed."],
            "stderr": "",
        },
        "pip-audit": {
            "status": "SKIPPED",
            "findings_count": None,
            "findings": [],
            "errors": ["No supported dependency manifest was found."],
            "stderr": "",
        },
        "gitleaks": {
            "status": "COMPLETED",
            "findings_count": 0,
            "findings": [],
            "errors": [],
            "stderr": "",
        },
    }
    analysis = {
        "summary": "One confirmed security issue was identified.",
        "findings": [{
            "id": "SEC-001",
            "severity": "High",
            "title": "Unsafe query construction",
            "file": "database.py",
            "line": 15,
            "evidence": "Untrusted input is interpolated into a query.",
            "impact": "Could permit unauthorized data access.",
            "recommendation": "Use a parameterized query.",
        }],
        "tools": [],
        "limitations": ["One scanner did not complete."],
    }

    async def fake_agent(agent_workflow_id, agent, payload):
        assert agent_workflow_id == workflow_id
        assert payload["scanner_results"] == scanner_results
        return analysis

    async def fake_emit(*args, **kwargs):
        pass

    def fake_scan(root, tools):
        assert root == tmp_path
        assert set(tools) == {
            "bandit",
            "gitleaks",
            "pip-audit",
            "semgrep",
        }
        return scanner_results

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        session_factory = async_sessionmaker(
            engine,
            expire_on_commit=False,
        )
        monkeypatch.setattr(workflow, "AsyncSessionLocal", session_factory)
        monkeypatch.setattr(routes, "AsyncSessionLocal", session_factory)
        monkeypatch.setattr(workflow, "scan", fake_scan)
        monkeypatch.setattr(workflow, "_agent", fake_agent)
        monkeypatch.setattr(workflow, "emit", fake_emit)

        async with session_factory() as session:
            session.add(Workflow(
                id=workflow_id,
                repository_url="https://github.com/acme/demo",
                status="running",
            ))
            await session.commit()

        await workflow._finish(
            workflow_id,
            tmp_path,
            {
                "qa": {"findings": []},
                "fixes": [],
                "approval_summary": {},
                "changes": [],
            },
            "https://github.com/acme/demo",
        )

        app = FastAPI()
        app.include_router(router, prefix="/api")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.get(
                f"/api/workflows/{workflow_id}"
            )

        assert response.status_code == 200
        report = response.json()["report"]
        assert report["security"]["analysis"]["findings"][0]["severity"] == "High"
        assert report["security"]["scanner_results"] == scanner_results
        assert report["final_report"]["security_summary"]["scanners_failed"] == 1
        assert report["final_report"]["security_summary"]["scanners_skipped"] == 1
    finally:
        await engine.dispose()
