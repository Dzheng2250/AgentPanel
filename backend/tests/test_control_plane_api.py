from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agent_panel.api import control_plane as control_api
from agent_panel.api import work_items as work_items_api
from agent_panel.backends import ProviderCapabilities, ProviderModel, ProviderModelCatalog
from agent_panel.control_plane.models import TaskAgentModelService
from agent_panel.control_plane.permissions import ToolApprovalService
from agent_panel.control_plane.service import ControlPlaneService
from agent_panel.db.models import AgentGroup, AgentProfile, Base, Task


@pytest.mark.asyncio
async def test_control_plane_view_and_legacy_endpoint(monkeypatch) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session, session.begin():
        session.add(AgentGroup(id="g", name="G", scenario="test"))
        session.add(
            AgentProfile(
                id="coordinator",
                display_name="Coordinator",
                role="facilitator",
                backend="claude-code",
                git_user_name="Coordinator",
                git_user_email="coordinator@example.test",
            )
        )
        session.add(
            Task(
                id="task-1",
                title="Task",
                description="Test",
                workspace_path=".",
                group_id="g",
            )
        )
    service = ControlPlaneService(factory)
    request_id = await service.bootstrap_task("task-1")
    control_api.set_service(service)
    control_api.set_approval_service(ToolApprovalService(factory))

    class CatalogProvider:
        name = "claude-code"

        def capabilities(self):
            return ProviderCapabilities(model_catalog=True, model_selection=True)

        async def list_models(self, *, force_refresh=False):
            return ProviderModelCatalog(
                provider=self.name,
                models=(
                    ProviderModel("default", "Default", is_default=True),
                    ProviderModel("sonnet", "Sonnet"),
                ),
                fetched_at="2026-07-27T00:00:00Z",
            )

    model_service = TaskAgentModelService(factory)
    model_service._providers["claude-code"] = CatalogProvider()  # type: ignore[assignment]
    monkeypatch.setattr(control_api, "_model_service", model_service)

    async def session_override():
        async with factory() as session:
            yield session

    app = FastAPI()
    app.include_router(control_api.router, prefix="/api")
    app.include_router(work_items_api.router, prefix="/api/work-items")
    app.dependency_overrides[control_api.get_session] = session_override
    app.dependency_overrides[work_items_api.get_session] = session_override

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        view = await client.get("/api/tasks/task-1/control-plane")
        permissions = await client.get("/api/tasks/task-1/agent-permissions")
        models = await client.get("/api/tasks/task-1/agent-models")
        catalog = await client.get("/api/providers/claude-code/models")
        patched_model = await client.patch(
            "/api/tasks/task-1/agent-models/coordinator",
            json={"model_id": "sonnet"},
        )
        patched = await client.patch(
            "/api/tasks/task-1/agent-permissions/coordinator",
            json={"permission_mode": "auto"},
        )
        legacy = await client.post("/api/work-items/wi-1/commit")
        cancel = await client.post(f"/api/wake-requests/{request_id}/cancel")
        replay = await client.post(f"/api/wake-requests/{request_id}/replay")

    assert view.status_code == 200
    assert view.json()["wake_requests"][0]["status"] == "pending"
    assert view.json()["wake_requests"][0]["route_message_id"]
    assert view.json()["agent_runs"][0]["inbound_message_id"]
    assert view.json()["a2a_messages"][0]["kind"] == "user_request"
    assert view.json()["task_agent_permissions"][0]["permission_mode"] == "default"
    assert view.json()["task_agent_models"][0]["model_id"] == "default"
    assert view.json()["tool_approvals"] == []
    assert permissions.json()[0]["profile_id"] == "coordinator"
    assert models.json()[0]["model_id"] == "default"
    assert catalog.json()["models"][1]["id"] == "sonnet"
    assert "account" not in catalog.json()
    assert patched_model.json()["model_id"] == "sonnet"
    assert patched.json()["permission_mode"] == "auto"
    assert legacy.status_code == 410
    assert cancel.json()["status"] == "canceled"
    assert replay.status_code == 201
    await engine.dispose()
