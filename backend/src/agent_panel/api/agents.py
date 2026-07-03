"""Agents API - profile + groups CRUD。"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.db.repo import AgentRepo, GroupRepo
from agent_panel.db.session import SessionLocal

router = APIRouter()


async def get_session() -> AsyncSession:
    async with SessionLocal() as s:
        yield s


class ProfileOut(BaseModel):
    id: str
    display_name: str
    role: str
    backend: str
    capabilities: list[str]
    git_user_name: str
    git_user_email: str
    system_prompt: str
    is_builtin: bool
    is_active: bool
    avatar_emoji: str | None = None
    color: str | None = None
    description: str | None = None
    created_at: str
    updated_at: str

    @classmethod
    def from_orm(cls, p) -> "ProfileOut":
        return cls(
            id=p.id,
            display_name=p.display_name,
            role=p.role,
            backend=p.backend,
            capabilities=json.loads(p.capabilities_json or "[]"),
            git_user_name=p.git_user_name,
            git_user_email=p.git_user_email,
            system_prompt=p.system_prompt,
            is_builtin=p.is_builtin,
            is_active=p.is_active,
            avatar_emoji=p.avatar_emoji,
            color=p.color,
            description=p.description,
            created_at=p.created_at,
            updated_at=p.updated_at,
        )


class ProfileCreate(BaseModel):
    id: str
    display_name: str
    role: str = "custom"
    backend: str = "claude-code"
    capabilities: list[str] = Field(default_factory=list)
    git_user_name: str
    git_user_email: str
    system_prompt: str = ""
    avatar_emoji: str | None = None
    color: str | None = None
    description: str | None = None


class GroupOut(BaseModel):
    id: str
    name: str
    description: str
    scenario: str
    icon: str | None
    is_builtin: bool
    members: list[dict[str, Any]] = []


class GroupCreate(BaseModel):
    id: str
    name: str
    description: str = ""
    scenario: str = "custom"
    icon: str | None = None
    members: list[str] = Field(default_factory=list)  # agent_profile_id 列表


@router.post("/groups", response_model=GroupOut, status_code=201)
async def create_group(body: GroupCreate, session: AsyncSession = Depends(get_session)):
    repo = GroupRepo(session)
    existing = await repo.get(body.id)
    if existing:
        raise HTTPException(409, f"group '{body.id}' already exists")
    g = await repo.upsert_group(
        id=body.id,
        name=body.name,
        description=body.description,
        scenario=body.scenario,
        icon=body.icon,
        is_builtin=False,
    )
    for aid in body.members:
        await repo.add_member(group_id=body.id, agent_profile_id=aid)
    await session.commit()
    members = await repo.get_members(g.id)
    return GroupOut(
        id=g.id, name=g.name, description=g.description,
        scenario=g.scenario, icon=g.icon, is_builtin=g.is_builtin,
        members=[
            {"agent_profile_id": p.id, "role_in_group": m.role_in_group,
             "display_name": p.display_name, "avatar_emoji": p.avatar_emoji}
            for m, p in members
        ],
    )


@router.delete("/groups/{group_id}", status_code=204)
async def delete_group(group_id: str, session: AsyncSession = Depends(get_session)):
    repo = GroupRepo(session)
    if await repo.get(group_id) is None:
        raise HTTPException(404, "group not found")
    ok = await repo.delete_group(group_id, allow_builtin=False)
    if not ok:
        raise HTTPException(400, "cannot delete builtin group")
    await session.commit()


@router.get("/profiles", response_model=list[ProfileOut])
async def list_profiles(
    role: str | None = None,
    builtin_only: bool = False,
    session: AsyncSession = Depends(get_session),
):
    repo = AgentRepo(session)
    profiles = await repo.list_profiles(role=role, builtin_only=builtin_only)
    return [ProfileOut.from_orm(p) for p in profiles]


@router.post("/profiles", response_model=ProfileOut, status_code=201)
async def create_profile(body: ProfileCreate, session: AsyncSession = Depends(get_session)):
    repo = AgentRepo(session)
    p = await repo.upsert_profile(
        id=body.id,
        display_name=body.display_name,
        role=body.role,
        backend=body.backend,
        capabilities=body.capabilities,
        git_user_name=body.git_user_name,
        git_user_email=body.git_user_email,
        system_prompt=body.system_prompt,
        is_builtin=False,
        avatar_emoji=body.avatar_emoji,
        color=body.color,
        description=body.description,
    )
    await session.commit()
    return ProfileOut.from_orm(p)


@router.get("/profiles/{profile_id}", response_model=ProfileOut)
async def get_profile(profile_id: str, session: AsyncSession = Depends(get_session)):
    p = await AgentRepo(session).get_profile(profile_id)
    if p is None:
        raise HTTPException(404, "profile not found")
    return ProfileOut.from_orm(p)


@router.delete("/profiles/{profile_id}", status_code=204)
async def delete_profile(profile_id: str, session: AsyncSession = Depends(get_session)):
    ok = await AgentRepo(session).delete_profile(profile_id)
    if not ok:
        raise HTTPException(404, "profile not found or is builtin")
    await session.commit()


@router.get("/groups", response_model=list[GroupOut])
async def list_groups(session: AsyncSession = Depends(get_session)):
    repo = GroupRepo(session)
    groups = await repo.list_groups()
    out = []
    for g in groups:
        members = await repo.get_members(g.id)
        out.append(GroupOut(
            id=g.id, name=g.name, description=g.description,
            scenario=g.scenario, icon=g.icon, is_builtin=g.is_builtin,
            members=[
                {"agent_profile_id": p.id, "role_in_group": m.role_in_group,
                 "display_name": p.display_name, "avatar_emoji": p.avatar_emoji}
                for m, p in members
            ],
        ))
    return out


@router.get("/groups/{group_id}", response_model=GroupOut)
async def get_group(group_id: str, session: AsyncSession = Depends(get_session)):
    repo = GroupRepo(session)
    g = await repo.get(group_id)
    if g is None:
        raise HTTPException(404, "group not found")
    members = await repo.get_members(g.id)
    return GroupOut(
        id=g.id, name=g.name, description=g.description,
        scenario=g.scenario, icon=g.icon, is_builtin=g.is_builtin,
        members=[
            {"agent_profile_id": p.id, "role_in_group": m.role_in_group,
             "display_name": p.display_name, "avatar_emoji": p.avatar_emoji}
            for m, p in members
        ],
    )


class GroupMemberBody(BaseModel):
    agent_profile_id: str
    role_in_group: str = "member"


@router.post("/groups/{group_id}/members", status_code=201)
async def add_group_member(
    group_id: str,
    body: GroupMemberBody,
    session: AsyncSession = Depends(get_session),
):
    repo = GroupRepo(session)
    g = await repo.get(group_id)
    if g is None:
        raise HTTPException(404, "group not found")
    await repo.add_member(
        group_id=group_id,
        agent_profile_id=body.agent_profile_id,
        role_in_group=body.role_in_group,
    )
    await session.commit()
    return {"ok": True}


@router.delete("/groups/{group_id}/members/{agent_id}", status_code=204)
async def remove_group_member(
    group_id: str,
    agent_id: str,
    session: AsyncSession = Depends(get_session),
):
    repo = GroupRepo(session)
    ok = await repo.remove_member(group_id, agent_id)
    if not ok:
        raise HTTPException(404, "membership not found")
    await session.commit()