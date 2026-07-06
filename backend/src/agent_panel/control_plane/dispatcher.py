"""Durable WakeRequest dispatcher and provider execution worker."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from contextlib import suppress
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_panel.backends import (
    AgentProvider,
    PermissionPolicy,
    ProviderSessionRef,
    RuntimeTool,
    SessionCreateRequest,
    TurnExecutionContext,
    TurnRequest,
    get_provider,
)
from agent_panel.control_plane.domain import SessionResult
from agent_panel.control_plane.service import ControlPlaneService
from agent_panel.db.control_plane_models import (
    AgentRun,
    ContextSnapshot,
    SessionBinding,
    SessionOutput,
    TaskWorkflow,
    WakeRequest,
    WorkflowEvent,
)
from agent_panel.db.models import AgentProfile, AgentSession, Task, _utcnow

log = logging.getLogger(__name__)

SUBMIT_RESULT_SCHEMA = SessionResult.model_json_schema()


class Dispatcher:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        service: ControlPlaneService,
        *,
        poll_interval: float = 0.5,
        lease_seconds: int = 60,
        worker_id: str | None = None,
        event_sink=None,
    ):
        self.session_factory = session_factory
        self.service = service
        self.poll_interval = poll_interval
        self.lease_seconds = lease_seconds
        self.worker_id = worker_id or f"worker-{uuid4()}"
        self.event_sink = event_sink
        self._providers: dict[str, AgentProvider] = {}
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._lease_lock = asyncio.Lock()

    async def start(self) -> None:
        await self.reconcile_unbootstrapped_tasks()
        await self.reconcile_legacy_routes()
        await self.reconcile_session_ledger()
        await self.recover_expired_leases()
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="a2a-dispatcher")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            await self._task
            self._task = None
        for provider in self._providers.values():
            # Provider sessions are disconnected lazily by process teardown.
            close_all = getattr(provider, "close_all", None)
            if close_all is not None:
                await close_all()

    async def _run(self) -> None:
        while not self._stop.is_set():
            request_id = await self.lease_next()
            if request_id is None:
                with suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=self.poll_interval)
                continue
            try:
                await self.execute(request_id)
                await self._notify(request_id)
            except Exception:
                log.exception("dispatcher failed request %s", request_id)
                await self.mark_failure(request_id, "dispatcher_exception")

    async def _notify(self, request_id: str) -> None:
        if self.event_sink is None:
            return
        async with self.session_factory() as session:
            request = await session.get(WakeRequest, request_id)
            if request is not None:
                await self.event_sink(
                    {
                        "type": "control_plane_updated",
                        "task_id": request.task_id,
                        "wake_request_id": request.id,
                        "status": request.status,
                    }
                )

    async def reconcile_unbootstrapped_tasks(self) -> int:
        """Repair the API-commit/bootstrap gap after process failure."""
        async with self.session_factory() as session:
            task_ids = (
                (
                    await session.execute(
                        select(Task.id)
                        .outerjoin(TaskWorkflow, TaskWorkflow.task_id == Task.id)
                        .where(
                            TaskWorkflow.task_id.is_(None),
                            Task.status.not_in({"done", "aborted", "failed"}),
                        )
                    )
                )
                .scalars()
                .all()
            )
        repaired = 0
        for task_id in task_ids:
            try:
                await self.service.bootstrap_task(task_id)
                repaired += 1
            except Exception:
                log.exception("failed to bootstrap task %s", task_id)
        return repaired

    async def reconcile_legacy_routes(self) -> int:
        async with self.session_factory() as session:
            task_ids = list(
                dict.fromkeys(
                    (
                        await session.execute(
                            select(WakeRequest.task_id).where(
                                WakeRequest.route_message_id.is_(None)
                            )
                        )
                    ).scalars()
                )
            )
        repaired = 0
        for task_id in task_ids:
            try:
                await self.service.bootstrap_task(task_id)
                repaired += 1
            except Exception:
                log.exception("failed to add v2 route envelope for task %s", task_id)
        return repaired

    async def reconcile_session_ledger(self) -> int:
        """Project existing control-plane bindings into the provider-session ledger."""
        async with self.session_factory() as session:
            bindings = list(
                (
                    await session.execute(
                        select(SessionBinding).where(
                            SessionBinding.external_session_id.is_not(None)
                        )
                    )
                ).scalars()
            )
        reconciled = 0
        for binding in bindings:
            assert binding.external_session_id is not None
            await self._sync_agent_session(
                binding,
                ProviderSessionRef(
                    provider=binding.provider,
                    external_id=binding.external_session_id,
                    profile_id=binding.agent_profile_id,
                    cwd=binding.cwd,
                    metadata=json.loads(binding.metadata_json or "{}"),
                ),
            )
            reconciled += 1
        return reconciled

    async def recover_expired_leases(self) -> int:
        now = datetime.now(UTC).isoformat()
        count = 0
        async with self.session_factory() as session, session.begin():
            rows = (
                await session.execute(
                    select(WakeRequest).where(
                        WakeRequest.status.in_({"leased", "running"}),
                        WakeRequest.lease_until < now,
                    )
                )
            ).scalars()
            for request in rows:
                request.status = "pending"
                request.lease_owner = None
                request.lease_until = None
                request.updated_at = _utcnow()
                binding = await session.get(SessionBinding, request.target_session_binding_id)
                if binding is not None:
                    binding.status = "sleeping"
                    binding.current_request_id = None
                count += 1
        return count

    async def lease_next(self) -> str | None:
        async with self._lease_lock:
            now = datetime.now(UTC).isoformat()
            lease_until = (datetime.now(UTC) + timedelta(seconds=self.lease_seconds)).isoformat()
            async with self.session_factory() as session, session.begin():
                candidates = (
                    await session.execute(
                        select(WakeRequest)
                        .where(
                            WakeRequest.status.in_({"pending", "retry_pending"}),
                            WakeRequest.available_at <= now,
                        )
                        .order_by(WakeRequest.priority.desc(), WakeRequest.created_at)
                    )
                ).scalars()
                for request in candidates:
                    binding = await session.get(SessionBinding, request.target_session_binding_id)
                    if binding is None or binding.status == "running":
                        continue
                    request.status = "leased"
                    request.lease_owner = self.worker_id
                    request.lease_until = lease_until
                    request.updated_at = _utcnow()
                    binding.status = "queued"
                    binding.current_request_id = request.id
                    return request.id
        return None

    async def execute(self, request_id: str) -> None:
        request, binding, run, profile, snapshot = await self._load_execution(request_id)
        provider = self._providers.setdefault(binding.provider, get_provider(binding.provider))
        runtime_tool = self._submission_tool(profile.id, snapshot)
        binding_metadata = json.loads(binding.metadata_json or "{}")
        tool_contract_version = "submit-turn-result-v3"
        prompt_version = hashlib.sha256(
            (profile.system_prompt + tool_contract_version).encode("utf-8")
        ).hexdigest()[:16]
        if binding.external_session_id and binding_metadata.get("prompt_version") == prompt_version:
            session_ref = await provider.restore_session(
                ProviderSessionRef(
                    provider=binding.provider,
                    external_id=binding.external_session_id,
                    profile_id=binding.agent_profile_id,
                    cwd=binding.cwd,
                    metadata=binding_metadata,
                )
            )
        else:
            if binding.external_session_id:
                await provider.close_session(
                    ProviderSessionRef(
                        provider=binding.provider,
                        external_id=binding.external_session_id,
                        profile_id=binding.agent_profile_id,
                        cwd=binding.cwd,
                        metadata=binding_metadata,
                    )
                )
            session_ref = await provider.create_session(
                SessionCreateRequest(
                    profile_id=profile.id,
                    cwd=binding.cwd,
                    task_id=binding.task_id,
                    session_title=(
                        f"EditBoard [{profile.display_name}|{profile.role}:{profile.id}] "
                        f"task:{binding.task_id[:8]}"
                    ),
                    system_instruction=self._system_instruction(profile.system_prompt),
                    permission_policy=PermissionPolicy(),
                    provider_options=json.loads(profile.backend_config_json or "{}"),
                    runtime_tools=(runtime_tool,),
                )
            )
            async with self.session_factory() as db, db.begin():
                row = await db.get(SessionBinding, binding.id)
                assert row is not None
                row.external_session_id = session_ref.external_id
                row.metadata_json = json.dumps(
                    {**session_ref.metadata, "prompt_version": prompt_version}
                )

        await self._sync_agent_session(binding, session_ref)
        await self._mark_running(request.id, binding.id, run.id)
        context = TurnExecutionContext(
            task_id=request.task_id,
            agent_run_id=run.id,
            wake_request_id=request.id,
            session_binding_id=binding.id,
            profile_id=profile.id,
            state_version=snapshot.state_version,
        )
        submitted = await asyncio.wait_for(
            self._run_provider_turn(
                provider,
                session_ref,
                self._build_prompt(request, run, snapshot),
                runtime_tool,
                context,
            ),
            timeout=self._remaining_seconds(request.deadline_at),
        )
        if not submitted:
            if await self._release_if_canceled(request.id, binding.id):
                return
            async with self.session_factory() as db, db.begin():
                request_row = await db.get(WakeRequest, request.id)
                assert request_row is not None
                request_row.repair_count += 1
            submitted = await asyncio.wait_for(
                self._run_provider_turn(
                    provider,
                    session_ref,
                    self._protocol_repair_prompt(profile.id, snapshot),
                    runtime_tool,
                    context,
                ),
                timeout=self._remaining_seconds(request.deadline_at),
            )
        if not submitted:
            await self.mark_protocol_invalid(request.id)
            await provider.close_session(session_ref)

    @staticmethod
    def _protocol_repair_prompt(profile_id: str, snapshot: ContextSnapshot) -> str:
        envelope = json.loads(snapshot.content_json)
        members = envelope.get("collaboration", {}).get("members", [])
        allowed_targets = [
            item.get("profile_id")
            for item in members
            if item.get("profile_id") not in {None, "", "coordinator", "user"}
        ]
        if profile_id == "coordinator":
            forward_example = {
                "state": "completed",
                "summary": "Route this message to one registered active profile_id.",
                "routing_proposal": {
                    "action": "forward",
                    "target_profile_id": allowed_targets[0]
                    if allowed_targets
                    else "NO_REGISTERED_TARGET",
                    "objective": "One concrete objective for the target role.",
                    "forwarded_content": "The complete content the target role must receive.",
                    "reason": "Why this registered target should handle the message.",
                },
            }
            complete_task_example = {
                "state": "completed",
                "summary": "Task concluded; no further dispatch needed this turn.",
                "routing_proposal": {
                    "action": "complete_task",
                    "reason": "There is no legal target to dispatch to next this turn.",
                },
            }
            examples_block = (
                f"Forward:\n{json.dumps(forward_example, ensure_ascii=False, indent=2)}\n\n"
                f"Complete_task:\n{json.dumps(complete_task_example, ensure_ascii=False, indent=2)}"
            )
            return (
                "PROTOCOL REPAIR. Your prior submit_turn_result call was rejected. "
                "The Control Plane does not infer routes from natural language. "
                "Call submit_turn_result exactly ONCE with a structured routing_proposal object. "
                "For forward, target_profile_id must be copied verbatim from the registered "
                f"allowed profile_id list: {allowed_targets}. "
                "Do not use empty strings, null, internal ids, message ids, request ids, "
                "state versions, XML, or JSON-encoded strings in object fields. The Control Plane injects all "
                "correlation metadata automatically.\n"
                f"{examples_block}"
            )
        example = {
            "state": "completed",
            "summary": "What was completed in this wake request.",
            "outbound_message": "The complete business response for the logical sender.",
        }
        return (
            "PROTOCOL REPAIR. Your prior submit_turn_result call was rejected. "
            "Do not send a natural-language response and do not use empty strings, null, XML, "
            "or a JSON-encoded string for object fields. Call submit_turn_result exactly once "
            f"using this JSON shape:\n{json.dumps(example, ensure_ascii=False, indent=2)}"
        )

    @staticmethod
    def _routing_schema_constraints(snapshot: ContextSnapshot | None) -> list[str]:
        if snapshot is None:
            return []
        try:
            envelope = json.loads(snapshot.content_json)
        except json.JSONDecodeError:
            return []
        members = envelope.get("collaboration", {}).get("members", [])
        allowed_targets = sorted(
            {
                str(member.get("profile_id"))
                for member in members
                if member.get("profile_id") not in {None, "", "coordinator", "user"}
            }
        )
        return allowed_targets

    def _submission_tool(
        self, profile_id: str, snapshot: ContextSnapshot | None = None
    ) -> RuntimeTool:
        async def submit(arguments: dict, context: TurnExecutionContext) -> dict:
            return await self.service.submit_result(
                wake_request_id=context.wake_request_id,
                payload=arguments,
            )

        schema = deepcopy(SUBMIT_RESULT_SCHEMA)
        properties = schema["properties"]
        properties.pop("final", None)
        properties["state"]["enum"] = [
            "completed",
            "input_required",
            "auth_required",
            "failed",
            "rejected",
        ]
        required = list(dict.fromkeys(schema.setdefault("required", [])))
        schema["required"] = required
        if profile_id == "coordinator":
            allowed_targets = self._routing_schema_constraints(snapshot)
            routing_def = schema["$defs"]["RoutingProposal"]
            routing_properties = routing_def["properties"]
            routing_def["allOf"] = [
                {
                    "if": {"properties": {"action": {"const": "forward"}}},
                    "then": {"required": ["target_profile_id", "objective", "forwarded_content"]},
                },
                {
                    "if": {"properties": {"action": {"const": "reply"}}},
                    "then": {"required": ["objective", "forwarded_content"]},
                },
                {
                    "if": {"properties": {"action": {"const": "ask_user"}}},
                    "then": {"required": ["forwarded_content"]},
                },
            ]
            routing_properties.pop("in_reply_to_message_id", None)
            routing_required = routing_def.setdefault("required", [])
            if "in_reply_to_message_id" in routing_required:
                routing_required.remove("in_reply_to_message_id")
            routing_properties["target_profile_id"] = {
                "anyOf": [
                    {"type": "string", "enum": allowed_targets},
                    {"type": "null"},
                ],
                "default": None,
                "description": (
                    "For action=forward, this MUST be one of the exact registered "
                    f"profile_id values for this task: {allowed_targets}. Do not use "
                    "display names, natural-language role names, or guessed aliases."
                ),
            }
            properties["routing_proposal"] = {
                "description": (
                    "Required. A structured RoutingProposal object. The Control Plane "
                    "routes only from these explicit fields; it never parses summary, "
                    "outbound_message, or natural language to infer a target.\n\n"
                    "For action=forward, target_profile_id is schema-limited to the "
                    "registered active task members in collaboration.members. objective "
                    "and forwarded_content must be non-empty.\n"
                    "For action=reply, the target is the inbound message's default requester; "
                    "do not provide a guessed target.\\n"
                    "For action=ask_user, forwarded_content must contain the exact question.\n"
                    "For complete_task/pause_task, reason must explain the deterministic stop.\n\n"
                    "Empty strings, null, bare strings, display names, and aliases are rejected."
                ),
                "$ref": "#/$defs/RoutingProposal",
            }
            if "routing_proposal" not in required:
                required.append("routing_proposal")
            role_description = (
                "Coordinator: must include a fully-populated RoutingProposal object; "
                "never null, never empty string, never a bare string."
            )
        else:
            properties["outbound_message"] = {
                "type": "string",
                "minLength": 1,
                "description": "Complete business content to return through coordinator.",
            }
            properties["routing_proposal"] = {"type": "null", "default": None}
            if "outbound_message" not in required:
                required.append("outbound_message")
            role_description = "Worker calls must include outbound_message and no routing_proposal."

        return RuntimeTool(
            name="submit_turn_result",
            description=(
                "Submit the only authoritative result for this wake request. "
                "Call exactly once when this turn is complete or requires input. "
                "state describes this wake request, not the whole task: use completed after "
                "producing an output or routing proposal. Do not use in_progress. final is "
                "deprecated and is derived automatically. " + role_description
            ),
            input_schema=schema,
            handler=submit,
        )

    async def _release_if_canceled(self, request_id: str, binding_id: str) -> bool:
        async with self.session_factory() as session, session.begin():
            request = await session.get(WakeRequest, request_id)
            if request is None or request.status != "canceled":
                return False
            binding = await session.get(SessionBinding, binding_id)
            task = await session.get(Task, request.task_id)
            if binding is not None and binding.current_request_id == request_id:
                binding.current_request_id = None
                binding.status = (
                    "inactive" if task is None or task.status == "aborted" else "sleeping"
                )
            return True

    async def _sync_agent_session(
        self, binding: SessionBinding, session_ref: ProviderSessionRef
    ) -> None:
        """Keep the provider-session ledger aligned with the control-plane binding."""
        async with self.session_factory() as db, db.begin():
            provider_session = (
                await db.execute(
                    select(AgentSession).where(AgentSession.session_id == session_ref.external_id)
                )
            ).scalar_one_or_none()
            metadata_json = json.dumps(
                {
                    "provider": session_ref.provider,
                    **session_ref.metadata,
                    "session_binding_id": binding.id,
                }
            )
            if provider_session is None:
                db.add(
                    AgentSession(
                        agent_profile_id=binding.agent_profile_id,
                        session_id=session_ref.external_id,
                        cwd=binding.cwd,
                        task_id=binding.task_id,
                        metadata_json=metadata_json,
                    )
                )
                return
            provider_session.agent_profile_id = binding.agent_profile_id
            provider_session.is_active = True
            provider_session.cwd = binding.cwd
            provider_session.task_id = binding.task_id
            provider_session.metadata_json = metadata_json
            provider_session.last_active_at = _utcnow()

    async def _load_execution(self, request_id: str):
        async with self.session_factory() as session:
            request = await session.get(WakeRequest, request_id)
            if request is None or request.status != "leased":
                raise RuntimeError("request_not_leased")
            binding = await session.get(SessionBinding, request.target_session_binding_id)
            run = await session.get(AgentRun, request.agent_run_id)
            if binding is None:
                raise RuntimeError("execution_binding_missing")
            profile = await session.get(AgentProfile, binding.agent_profile_id)
            snapshot = await session.get(ContextSnapshot, request.context_snapshot_id)
            if not all((binding, run, profile, snapshot)):
                raise RuntimeError("execution_state_missing")
            assert run is not None and profile is not None and snapshot is not None
            return request, binding, run, profile, snapshot

    async def _mark_running(self, request_id: str, binding_id: str, run_id: str) -> None:
        async with self.session_factory() as session, session.begin():
            request = await session.get(WakeRequest, request_id)
            binding = await session.get(SessionBinding, binding_id)
            run = await session.get(AgentRun, run_id)
            assert request is not None and binding is not None and run is not None
            request.status = "running"
            binding.status = "running"
            run.state = "working"
            run.started_at = run.started_at or _utcnow()

    @staticmethod
    def _remaining_seconds(deadline_at: str) -> float:
        deadline = datetime.fromisoformat(deadline_at.replace("Z", "+00:00"))
        return max(1.0, (deadline - datetime.now(UTC)).total_seconds())

    async def _run_provider_turn(
        self,
        provider: AgentProvider,
        session_ref: ProviderSessionRef,
        prompt: str,
        runtime_tool: RuntimeTool,
        context: TurnExecutionContext,
    ) -> bool:
        submitted = False
        raw: list[str] = []
        terminal: dict = {}
        async for event in provider.run_turn(
            session_ref,
            TurnRequest(
                prompt=prompt,
                permission_policy=PermissionPolicy(),
                runtime_tools=(runtime_tool,),
                execution_context=context,
            ),
        ):
            if event.type == "text_delta" and event.data:
                raw.append(str(event.data))
            elif event.type == "result_submitted":
                submitted = bool((event.data or {}).get("accepted"))
            elif event.type in {"completed", "failed"}:
                terminal = event.data or {}
        if submitted:
            await self._update_telemetry(
                context.wake_request_id,
                raw_text="".join(raw),
                cost_usd=float(terminal.get("total_cost_usd") or 0),
                duration_ms=int(terminal.get("duration_ms") or 0),
            )
        return submitted

    async def _update_telemetry(
        self, request_id: str, *, raw_text: str, cost_usd: float, duration_ms: int
    ) -> None:
        async with self.session_factory() as session, session.begin():
            output = (
                await session.execute(
                    select(SessionOutput).where(SessionOutput.wake_request_id == request_id)
                )
            ).scalar_one_or_none()
            if output is not None:
                output.raw_text = raw_text
                output.cost_usd = cost_usd
                output.duration_ms = duration_ms
                binding = await session.get(SessionBinding, output.session_binding_id)
                if binding is not None and binding.external_session_id:
                    provider_session = (
                        await session.execute(
                            select(AgentSession).where(
                                AgentSession.session_id == binding.external_session_id
                            )
                        )
                    ).scalar_one_or_none()
                    if provider_session is not None:
                        provider_session.total_cost_usd += cost_usd
                        provider_session.last_active_at = _utcnow()

    async def mark_protocol_invalid(self, request_id: str) -> None:
        task_id = None
        source_profile_id = None
        async with self.session_factory() as session, session.begin():
            request = await session.get(WakeRequest, request_id)
            if request is None or request.status == "completed":
                return
            run = await session.get(AgentRun, request.agent_run_id)
            task_id = request.task_id
            source_profile_id = run.agent_profile_id if run else None
            request.status = "failed"
            request.last_error_json = json.dumps({"code": "protocol_invalid"})
            binding = await session.get(SessionBinding, request.target_session_binding_id)
            if binding:
                external_session_id = binding.external_session_id
                binding.status = "sleeping"
                binding.current_request_id = None
                binding.external_session_id = None
                binding.metadata_json = "{}"
                if external_session_id:
                    provider_session = (
                        await session.execute(
                            select(AgentSession).where(
                                AgentSession.session_id == external_session_id
                            )
                        )
                    ).scalar_one_or_none()
                    if provider_session is not None:
                        provider_session.is_active = False
                        provider_session.last_active_at = _utcnow()
            existing = (
                await session.execute(
                    select(SessionOutput).where(SessionOutput.wake_request_id == request.id)
                )
            ).scalar_one_or_none()
            if existing is None:
                session.add(
                    SessionOutput(
                        response_id=str(uuid4()),
                        task_id=request.task_id,
                        agent_run_id=request.agent_run_id,
                        session_binding_id=request.target_session_binding_id,
                        wake_request_id=request.id,
                        protocol_status="invalid",
                        validation_errors_json=json.dumps(
                            ["submit_turn_result was not accepted after one repair turn"]
                        ),
                    )
                )
            session.add(
                WorkflowEvent(
                    task_id=request.task_id,
                    event_type="protocol.invalid",
                    state_version=0,
                    payload_json=json.dumps({"request_id": request.id}),
                )
            )
        await self._maybe_pause_on_protocol_loop(task_id, source_profile_id)

    async def mark_failure(self, request_id: str, message: str) -> None:
        task_id = None
        source_profile_id = None
        exhausted = False
        async with self.session_factory() as session, session.begin():
            request = await session.get(WakeRequest, request_id)
            if request is None or request.status == "completed":
                return
            run = await session.get(AgentRun, request.agent_run_id)
            task_id = request.task_id
            source_profile_id = run.agent_profile_id if run else None
            request.attempt += 1
            request.last_error_json = json.dumps({"message": message})
            request.lease_owner = None
            request.lease_until = None
            if request.attempt < request.max_attempts:
                request.status = "retry_pending"
                request.available_at = (
                    datetime.now(UTC) + timedelta(seconds=2**request.attempt)
                ).isoformat()
            else:
                request.status = "dead_letter"
                exhausted = True
            binding = await session.get(SessionBinding, request.target_session_binding_id)
            if binding:
                binding.status = "sleeping"
                binding.current_request_id = None
        if exhausted:
            await self._escalate_failure(task_id, source_profile_id, "retry_exhausted")

    async def _escalate_failure(
        self, task_id: str | None, source_profile_id: str | None, reason: str
    ) -> None:
        if task_id is None:
            return
        if source_profile_id == "coordinator":
            await self._pause_for_user(task_id, reason=reason)
            return
        try:
            await self.service.route_control_plane_error(
                task_id=task_id,
                source_profile_id=source_profile_id,
                reason=reason,
            )
        except Exception:
            log.exception("failed to escalate %s for task %s", reason, task_id)

    # How many recent ``protocol.invalid`` events trigger a hard pause + ask-user
    # instead of looping coordinator-mediated routing. Picked to tolerate 2
    # single failures (network blips, transient context weirdness) before
    # alerting the user, but small enough that a stuck loop is bounded.
    PROTOCOL_LOOP_THRESHOLD = 3

    async def _maybe_pause_on_protocol_loop(
        self, task_id: str | None, source_profile_id: str | None
    ) -> None:
        if task_id is None:
            return
        async with self.session_factory() as session:
            recent_invalid = (
                (
                    await session.execute(
                        select(WorkflowEvent)
                        .where(
                            WorkflowEvent.task_id == task_id,
                            WorkflowEvent.event_type == "protocol.invalid",
                        )
                        .order_by(WorkflowEvent.created_at.desc())
                        .limit(self.PROTOCOL_LOOP_THRESHOLD)
                    )
                )
                .scalars()
                .all()
            )
        if len(recent_invalid) < self.PROTOCOL_LOOP_THRESHOLD:
            # Still under threshold — let the coordinator keep trying.
            await self._escalate_failure(task_id, source_profile_id, "protocol_invalid")
            return
        # Loop detected: pause workflow and ask the user. We deliberately do
        # NOT call _escalate_failure here because that would route back to
        # the coordinator and restart the loop.
        log.warning(
            "task %s hit protocol_invalid threshold (%d) — pausing for user input",
            task_id,
            self.PROTOCOL_LOOP_THRESHOLD,
        )
        await self._pause_for_user(task_id, reason="protocol_repair_loop_threshold_reached")

    async def _pause_for_user(self, task_id: str, *, reason: str) -> None:
        """Pause the workflow and emit ``user_input_required``.

        No further routing — user must explicitly intervene.
        """
        async with self.session_factory() as session, session.begin():
            workflow = await session.get(TaskWorkflow, task_id)
            if workflow is not None:
                workflow.status = "paused"
                workflow.updated_at = _utcnow()
            session.add(
                WorkflowEvent(
                    task_id=task_id,
                    event_type="user_input_required",
                    state_version=workflow.state_version if workflow else 0,
                    payload_json=json.dumps({"reason": reason}),
                )
            )

    @staticmethod
    def _system_instruction(role_prompt: str) -> str:
        return (
            f"{role_prompt}\n\n"
            "You operate inside the EditBoard A2A Control Plane. The Control Plane "
            "is a strict dispatcher over structured fields and never parses your "
            "natural-language text. Concrete rules:\n\n"
            "- Ordinary (non-coordinator) roles return an outbound_message (non-empty) "
            "and may optionally provide a non-authoritative routing_hint. Every "
            "result goes back through the Coordinator.\n"
            "- The Coordinator returns exactly one routing_proposal — a structured "
            "object, not null and not an empty string. For action=forward, copy one "
            "profile_id verbatim from the deterministic routing_options.forward_targets "
            "list. Do not include message ids, request ids, run ids, session ids, "
            "leases, or state versions; the Control Plane injects those fields.\n"
            "- No role ever wakes another session, calls query(), or otherwise "
            "bypasses the Control Plane. Before ending every wake request, call "
            "`submit_turn_result` exactly once."
        )

    @staticmethod
    def _build_prompt(request: WakeRequest, run: AgentRun, snapshot: ContextSnapshot) -> str:
        envelope = json.loads(snapshot.content_json)
        task = envelope.get("task") or {}
        inbound = envelope.get("inbound_message") or {}
        collaboration = envelope.get("collaboration") or {}
        is_coordinator = run.agent_profile_id == "coordinator"

        visible: dict[str, Any] = {
            "task": {
                "title": task.get("title"),
                **({"description": task.get("description")} if task.get("description") else {}),
            },
            "objective": envelope.get("objective"),
            "message": {
                "kind": inbound.get("kind"),
                "from": inbound.get("logical_from_id"),
                "to": inbound.get("logical_to_id"),
                "content": inbound.get("content"),
            },
            "response": {
                "tool": "submit_turn_result",
                "contract": (
                    "Submit one routing_proposal. The Control Plane injects correlation metadata."
                    if is_coordinator
                    else "Submit one outbound_message. Do not route directly."
                ),
            },
        }
        if is_coordinator:
            visible["routing_options"] = {
                "forward_targets": [
                    {
                        "profile_id": member.get("profile_id"),
                        "display_name": member.get("display_name"),
                        "role": member.get("role"),
                        "role_in_group": member.get("role_in_group"),
                        "capabilities": member.get("capabilities", []),
                        "brief": member.get("collaboration_brief", ""),
                    }
                    for member in collaboration.get("members", [])
                    if member.get("profile_id") not in {None, "", "coordinator", "user"}
                ],
                "reply": "Use action=reply to return content to the current message's requester.",
                "ask_user": "Use action=ask_user only when a human decision is required.",
            }
        return (
            "# WakeRequest\n\n"
            "You will see only business content and deterministic routing options. "
            "Internal ids, message ids, request ids, session ids, state versions, and leases "
            "are intentionally hidden and injected by the Control Plane.\n\n"
            f"```json\n{json.dumps(visible, ensure_ascii=False, indent=2)}\n```\n\n"
            "Complete only the stated objective. Use ordinary Claude Code tools as needed. "
            "Finish by calling `submit_turn_result`; a natural-language answer alone is invalid."
        )
