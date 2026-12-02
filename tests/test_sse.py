import asyncio
from types import SimpleNamespace

import pytest
from starlette.requests import Request

import api.routes as routes
from schemas.api import WorkflowCreate


class _Session:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False

    def add(self, record):
        pass

    async def commit(self):
        pass

    async def get(self, model, workflow_id):
        return SimpleNamespace(status="running")


def _request(last_event_id=None):
    headers = []
    if last_event_id is not None:
        headers.append((b"last-event-id", last_event_id.encode()))

    return Request({
        "type": "http",
        "method": "GET",
        "scheme": "http",
        "path": "/api/workflows/workflow-1/events",
        "headers": headers,
        "query_string": b"",
        "server": ("test", 80),
        "client": ("127.0.0.1", 12345),
    })


@pytest.mark.asyncio
async def test_event_stream_sends_heartbeat_when_idle(monkeypatch):
    monkeypatch.setattr(routes, "SSE_HEARTBEAT_INTERVAL", 0)
    monkeypatch.setattr(routes, "AsyncSessionLocal", _Session)
    monkeypatch.setattr(
        routes,
        "get_events",
        lambda workflow_id, cursor: asyncio.sleep(0, result=[]),
    )

    response = await routes.stream_events("workflow-1", _request())
    iterator = response.body_iterator

    try:
        assert await anext(iterator) == ": keep-alive\n\n"
    finally:
        await iterator.aclose()


@pytest.mark.asyncio
async def test_event_stream_resumes_after_last_event_id(monkeypatch):
    cursors = []

    async def get_events(workflow_id, cursor):
        cursors.append(cursor)
        return [{
            "id": cursor + 1,
            "stage": "qa_analysis",
            "level": "info",
            "message": "Analysis complete",
            "payload": {},
            "created_at": "2026-12-02T00:00:00+00:00",
        }]

    monkeypatch.setattr(routes, "SSE_HEARTBEAT_INTERVAL", 30)
    monkeypatch.setattr(routes, "AsyncSessionLocal", _Session)
    monkeypatch.setattr(routes, "get_events", get_events)

    response = await routes.stream_events(
        "workflow-1",
        _request("24"),
    )
    iterator = response.body_iterator

    try:
        chunk = await anext(iterator)
        assert cursors == [24]
        assert chunk.startswith("id: 25\n")
    finally:
        await iterator.aclose()


@pytest.mark.asyncio
async def test_workflow_keeps_running_after_event_stream_disconnect(
    monkeypatch,
):
    started = asyncio.Event()
    finish = asyncio.Event()
    workflow_task = None

    async def execute_workflow(workflow_id, repository_url):
        started.set()
        await finish.wait()

    async def get_events(workflow_id, cursor):
        return []

    monkeypatch.setattr(routes, "AsyncSessionLocal", _Session)
    monkeypatch.setattr(routes, "execute_workflow", execute_workflow)
    monkeypatch.setattr(routes, "get_events", get_events)
    monkeypatch.setattr(routes, "SSE_HEARTBEAT_INTERVAL", 0)

    try:
        result = await routes.start_workflow(
            WorkflowCreate(
                repository_url="https://github.com/acme/demo",
            )
        )
        workflow_task = routes.tasks[result["workflow_id"]]
        await started.wait()

        response = await routes.stream_events(
            result["workflow_id"],
            _request(),
        )
        iterator = response.body_iterator
        await anext(iterator)
        await iterator.aclose()

        assert not workflow_task.done()
        assert not workflow_task.cancelled()
    finally:
        finish.set()
        if workflow_task is not None:
            await workflow_task
            routes.tasks.pop(result["workflow_id"], None)
