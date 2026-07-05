from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agent_panel.db.models import AgentGroup, AgentGroupMembership, AgentProfile, Base
from agent_panel.db.repo.agent_repo import AgentRepo


@pytest.mark.asyncio
async def test_delete_custom_profile_deactivates_and_removes_memberships() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session, session.begin():
        session.add(AgentGroup(id="g", name="G", scenario="test"))
        session.add(
            AgentProfile(
                id="custom",
                display_name="Custom",
                role="custom",
                backend="claude-code",
                git_user_name="Custom",
                git_user_email="custom@example.test",
            )
        )
        session.add(AgentGroupMembership(group_id="g", agent_profile_id="custom"))

    async with factory() as session, session.begin():
        assert await AgentRepo(session).delete_profile("custom") is True

    async with factory() as session:
        profile = await session.get(AgentProfile, "custom")
        visible = await AgentRepo(session).list_profiles()
        membership = await session.get(AgentGroupMembership, ("g", "custom"))
    assert profile is not None
    assert profile.is_active is False
    assert membership is None
    assert [item.id for item in visible] == []
    await engine.dispose()
