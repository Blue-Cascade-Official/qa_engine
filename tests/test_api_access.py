from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

import api.routes as routes
import database.session as database_session
from api.routes import router
from database.models import Approval, Workflow
from main import app as qa_engine_app


class _FakeSession:
    def __init__(self, workflow=None, approvals=None):
        self.workflow = workflow
        self.approvals = approvals or []
        self.records = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False

    async def get(self, model, workflow_id):
        return self.workflow

    async def scalar(self, statement):
        return None

    async def scalars(self, statement):
        return SimpleNamespace(all=lambda: self.approvals)

    def add(self, record):
        self.records.append(record)

    async def commit(self):
        pass


def _client(client_host="127.0.0.1", host="localhost"):
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(
        app,
        base_url=f"http://{host}",
        client=(client_host, 12345),
    )


def _close_task(coroutine):
    coroutine.close()
    return object()


def test_workflow_creation_works_without_tokens(monkeypatch):
    session = _FakeSession()
    monkeypatch.setattr(routes, "AsyncSessionLocal", lambda: session)
    monkeypatch.setattr(routes.asyncio, "create_task", _close_task)

    response = _client().post(
        "/api/workflows",
        json={"repository_url": "https://github.com/acme/demo"},
    )

    assert response.status_code == 200
    result = response.json()
    assert set(result) == {"workflow_id", "status"}
    assert len(session.records) == 1
    assert isinstance(session.records[0], Workflow)
    routes.tasks.pop(result["workflow_id"], None)


def test_workflow_status_works_without_tokens(monkeypatch):
    session = _FakeSession(SimpleNamespace(
        id="workflow-1",
        repository_url="https://github.com/acme/demo",
        status="running",
        current_stage="repository",
        created_at=datetime.now(timezone.utc),
        report=None,
    ))
    monkeypatch.setattr(routes, "AsyncSessionLocal", lambda: session)

    response = _client().get("/api/workflows/workflow-1")

    assert response.status_code == 200
    assert response.json()["id"] == "workflow-1"
    assert response.json()["status"] == "running"


def test_approval_without_tokens_keeps_exact_fix_id_validation(monkeypatch):
    workflow = SimpleNamespace(
        status="awaiting_approval",
        report={"fixes": [{"id": "F-001,F-005"}]},
    )
    session = _FakeSession(workflow)
    monkeypatch.setattr(routes, "AsyncSessionLocal", lambda: session)
    client = _client()

    approved = client.post(
        "/api/workflows/workflow-1/approvals",
        json={
            "decisions": [{
                "fix_id": "F-001,F-005",
                "approved": True,
            }]
        },
    )
    unknown = client.post(
        "/api/workflows/workflow-1/approvals",
        json={
            "decisions": [{
                "fix_id": "F-001",
                "approved": True,
            }]
        },
    )

    assert approved.status_code == 200
    assert approved.json() == {"saved": 1}
    assert any(
        isinstance(record, Approval)
        and record.fix_id == "F-001,F-005"
        for record in session.records
    )
    assert unknown.status_code == 400
    assert "Unknown fix id" in unknown.json()["detail"]


def test_resume_works_without_tokens(monkeypatch):
    workflow = SimpleNamespace(
        status="awaiting_approval",
        report={"fixes": [{"id": "F-001"}]},
    )
    session = _FakeSession(
        workflow,
        approvals=[SimpleNamespace(fix_id="F-001")],
    )
    monkeypatch.setattr(routes, "AsyncSessionLocal", lambda: session)
    monkeypatch.setattr(routes.asyncio, "create_task", _close_task)

    response = _client().post("/api/workflows/workflow-1/resume")

    assert response.status_code == 200
    assert response.json() == {"status": "resumed"}
    assert workflow.status == "running"
    routes.tasks.pop("workflow-1", None)


def test_main_app_is_accessible_remotely_without_tokens():
    local_client = TestClient(
        qa_engine_app,
        base_url="http://localhost",
        client=("127.0.0.1", 12345),
    )
    remote_client = TestClient(
        qa_engine_app,
        base_url="http://qa-engine.example.com",
        client=("192.0.2.10", 12345),
    )
    forwarded_client = TestClient(
        qa_engine_app,
        base_url="http://qa-engine.example.com",
        client=("192.0.2.10", 12345),
    )

    local_response = local_client.get("/", follow_redirects=False)
    remote_response = remote_client.get("/", follow_redirects=False)
    forwarded_response = forwarded_client.get(
        "/",
        headers={"X-Forwarded-For": "127.0.0.1"},
        follow_redirects=False,
    )

    assert local_response.status_code == 307
    assert remote_response.status_code == 307
    assert forwarded_response.status_code == 307


@pytest.mark.asyncio
async def test_startup_removes_legacy_workflow_access_table(monkeypatch):
    test_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with test_engine.begin() as connection:
            await connection.execute(text(
                "CREATE TABLE workflow_access "
                "(workflow_id TEXT PRIMARY KEY, token_hash TEXT NOT NULL)"
            ))

        monkeypatch.setattr(database_session, "engine", test_engine)
        await database_session.init_db()

        async with test_engine.connect() as connection:
            legacy_table_exists = await connection.run_sync(
                lambda sync_connection: inspect(
                    sync_connection
                ).has_table("workflow_access")
            )
            workflow_table_exists = await connection.run_sync(
                lambda sync_connection: inspect(
                    sync_connection
                ).has_table("workflows")
            )

        assert not legacy_table_exists
        assert workflow_table_exists
    finally:
        await test_engine.dispose()
