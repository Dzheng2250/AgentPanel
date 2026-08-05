"""Durable WakeRequest dispatcher and provider execution worker."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from contextlib import suppress
from datetime import UTC, datetime, timedelta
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
from agent_panel.control_plane.constants import (
    COORDINATOR_PROFILE_ID,
    BindingState,
    RunState,
    WakeRequestState,
    WorkflowEventType,
    WorkflowState,
)
from agent_panel.control_plane.models import TaskAgentModelService
from agent_panel.control_plane.permissions import ToolApprovalService
from agent_panel.control_plane.policy import (
    DEFAULT_LEASE_SECONDS,
    DEFAULT_POLL_INTERVAL,
    MIN_REMAINING_SECONDS,
    PROMPT_VERSION_HASH_PREFIX,
    PROTOCOL_LOOP_THRESHOLD,
    RETRY_BACKOFF_BASE,
    SESSION_TITLE_ID_PREFIX,
    TOOL_CONTRACT_VERSION,
)
from agent_panel.control_plane.prompt_builder import (
    build_protocol_repair_prompt,
    build_system_instruction,
    build_wake_prompt,
)
from agent_panel.control_plane.runtime_tools import (
    build_submission_tool,
    routing_schema_constraints,
)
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


class Dispatcher:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        service: ControlPlaneService,
        *,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        worker_id: str | None = None,
        event_sink=None,
    ):
        self.session_factory = session_factory
        self.service = service
        self.poll_interval = poll_interval
        self.lease_seconds = lease_seconds
        self.worker_id = worker_id or f"worker-{uuid4()}"
        self.event_sink = event_sink
        self.approvals = ToolApprovalService(session_factory, event_sink=event_sink)
        self.models = TaskAgentModelService(session_factory)
        self._providers: dict[str, AgentProvider] = {}
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._lease_lock = asyncio.Lock()

    async def start(self) -> None:
        await self.reconcile_unbootstrapped_tasks()
        await self.service.reconcile_task_statuses()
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
                task = await session.get(Task, request.task_id)
                if task is not None:
                    await self.event_sink(
                        {
                            "type": "task_status",
                            "task_id": task.id,
                            "status": task.status,
                        }
                    )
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
                            Task.status.not_in({"done", "aborted", WakeRequestState.FAILED.value}),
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
                        WakeRequest.status.in_(
                            {WakeRequestState.LEASED.value, WakeRequestState.RUNNING.value}
                        ),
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
                    binding.status = BindingState.SLEEPING.value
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
                            WakeRequest.status.in_(
                                {
                                    WakeRequestState.PENDING.value,
                                    WakeRequestState.RETRY_PENDING.value,
                                }
                            ),
                            WakeRequest.available_at <= now,
                        )
                        .order_by(WakeRequest.priority.desc(), WakeRequest.created_at)
                    )
                ).scalars()
                for request in candidates:
                    binding = await session.get(SessionBinding, request.target_session_binding_id)
                    if binding is None or binding.status == BindingState.RUNNING.value:
                        continue
                    request.status = WakeRequestState.LEASED.value
                    request.lease_owner = self.worker_id
                    request.lease_until = lease_until
                    request.updated_at = _utcnow()
                    binding.status = BindingState.QUEUED.value
                    binding.current_request_id = request.id
                    return request.id
        return None

    async def execute(self, request_id: str) -> None:
        request, binding, run, profile, snapshot = await self._load_execution(request_id)
        provider = self._providers.setdefault(binding.provider, get_provider(binding.provider))
        runtime_tool = self._submission_tool(profile.id, snapshot)
        permission_policy = await self._permission_policy(request.task_id, profile.id)
        model_id = await self.models.get_model_id(request.task_id, profile.id)
        binding_metadata = json.loads(binding.metadata_json or "{}")
        tool_contract_version = TOOL_CONTRACT_VERSION
        prompt_version = hashlib.sha256(
            (profile.system_prompt + tool_contract_version).encode("utf-8")
        ).hexdigest()[:PROMPT_VERSION_HASH_PREFIX]
        is_session_continuation = bool(
            binding.external_session_id and binding_metadata.get("prompt_version") == prompt_version
        )
        if is_session_continuation:
            session_ref = await provider.restore_session(
                ProviderSessionRef(
                    provider=binding.provider,
                    external_id=binding.external_session_id,
                    profile_id=binding.agent_profile_id,
                    cwd=binding.cwd,
                    metadata={
                        **binding_metadata,
                        "model_id": model_id,
                        "requested_model_id": model_id,
                    },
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
                        f"task:{binding.task_id[:SESSION_TITLE_ID_PREFIX]}"
                    ),
                    system_instruction=self._system_instruction(profile.system_prompt),
                    permission_policy=permission_policy,
                    model_id=model_id,
                    provider_options=json.loads(profile.backend_config_json or "{}"),
                    runtime_tools=(runtime_tool,),
                )
            )
            async with self.session_factory() as db, db.begin():
                row = await db.get(SessionBinding, binding.id)
                assert row is not None
                row.external_session_id = session_ref.external_id
                row.metadata_json = json.dumps(
                    {
                        **session_ref.metadata,
                        "prompt_version": prompt_version,
                        "requested_model_id": model_id,
                    }
                )

        session_ref = ProviderSessionRef(
            provider=session_ref.provider,
            external_id=session_ref.external_id,
            profile_id=session_ref.profile_id,
            cwd=session_ref.cwd,
            metadata={**session_ref.metadata, "requested_model_id": model_id},
        )
        async with self.session_factory() as db, db.begin():
            row = await db.get(SessionBinding, binding.id)
            assert row is not None
            metadata = json.loads(row.metadata_json or "{}")
            row.metadata_json = json.dumps(
                {**metadata, **session_ref.metadata, "requested_model_id": model_id}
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
        submitted = await self._run_turn_with_deadline(
            request_id=request.id,
            provider=provider,
            session_ref=session_ref,
            prompt=self._build_prompt(
                request,
                run,
                snapshot,
                include_recovery_context=not is_session_continuation,
            ),
            runtime_tool=runtime_tool,
            context=context,
            permission_policy=permission_policy,
            model_id=model_id,
            deadline_at=request.deadline_at,
        )
        if not submitted:
            if await self._release_if_canceled(request.id, binding.id):
                return
            async with self.session_factory() as db, db.begin():
                request_row = await db.get(WakeRequest, request.id)
                assert request_row is not None
                request_row.repair_count += 1
            submitted = await self._run_turn_with_deadline(
                request_id=request.id,
                provider=provider,
                session_ref=session_ref,
                prompt=self._protocol_repair_prompt(profile.id, snapshot),
                runtime_tool=runtime_tool,
                context=context,
                permission_policy=permission_policy,
                model_id=model_id,
                deadline_at=request.deadline_at,
            )
        if not submitted:
            await self.mark_protocol_invalid(request.id)

    async def _run_turn_with_deadline(
        self,
        *,
        request_id: str,
        provider: AgentProvider,
        session_ref: ProviderSessionRef,
        prompt: str,
        runtime_tool: RuntimeTool,
        context: TurnExecutionContext,
        permission_policy: PermissionPolicy,
        deadline_at: str,
        model_id: str = "default",
    ) -> bool:
        """Run one SDK turn without misclassifying a user-approval pause.

        ``can_use_tool`` blocks inside the provider until the frontend decides.
        A normal turn deadline must cancel that in-process callback, but the
        durable request remains ``approval_required`` and awaits a later user
        decision; it is not a retryable provider failure.
        """

        try:
            return await asyncio.wait_for(
                self._run_provider_turn(
                    provider,
                    session_ref,
                    prompt,
                    runtime_tool,
                    context,
                    permission_policy,
                    model_id,
                ),
                timeout=self._remaining_seconds(deadline_at),
            )
        except TimeoutError:
            if await self.approvals.has_pending_approval(request_id):
                log.info("wake request %s remains paused for tool approval", request_id)
                return True
            raise

    @staticmethod
    def _protocol_repair_prompt(profile_id: str, snapshot: ContextSnapshot) -> str:
        return build_protocol_repair_prompt(profile_id, snapshot)

    @staticmethod
    def _routing_schema_constraints(snapshot: ContextSnapshot | None) -> list[str]:
        return routing_schema_constraints(snapshot)

    async def _permission_policy(self, task_id: str, profile_id: str) -> PermissionPolicy:
        mode = await self.approvals.get_permission_mode(task_id, profile_id)
        return PermissionPolicy(
            provider_overrides={
                "claude_code_permission_mode": mode,
                "tool_approval_handler": self.approvals.request_tool_approval,
            }
        )

    def _submission_tool(
        self, profile_id: str, snapshot: ContextSnapshot | None = None
    ) -> RuntimeTool:
        async def submit(arguments: dict, context: TurnExecutionContext) -> dict:
            return await self.service.submit_result(
                wake_request_id=context.wake_request_id,
                payload=arguments,
            )

        return build_submission_tool(profile_id, snapshot, submit)

    async def _release_if_canceled(self, request_id: str, binding_id: str) -> bool:
        async with self.session_factory() as session, session.begin():
            request = await session.get(WakeRequest, request_id)
            if request is None or request.status != WakeRequestState.CANCELED.value:
                return False
            binding = await session.get(SessionBinding, binding_id)
            task = await session.get(Task, request.task_id)
            if binding is not None and binding.current_request_id == request_id:
                binding.current_request_id = None
                binding.status = (
                    BindingState.INACTIVE.value
                    if task is None or task.status == "aborted"
                    else BindingState.SLEEPING.value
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
            if request is None or request.status != WakeRequestState.LEASED.value:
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
            request.status = WakeRequestState.RUNNING.value
            binding.status = BindingState.RUNNING.value
            run.state = RunState.WORKING.value
            run.started_at = run.started_at or _utcnow()

    @staticmethod
    def _remaining_seconds(deadline_at: str) -> float:
        deadline = datetime.fromisoformat(deadline_at.replace("Z", "+00:00"))
        return max(MIN_REMAINING_SECONDS, (deadline - datetime.now(UTC)).total_seconds())

    async def _run_provider_turn(
        self,
        provider: AgentProvider,
        session_ref: ProviderSessionRef,
        prompt: str,
        runtime_tool: RuntimeTool,
        context: TurnExecutionContext,
        permission_policy: PermissionPolicy,
        model_id: str,
    ) -> bool:
        submitted = False
        raw: list[str] = []
        terminal: dict = {}
        actual_model_id: str | None = None
        async for event in provider.run_turn(
            session_ref,
            TurnRequest(
                prompt=prompt,
                permission_policy=permission_policy,
                model_id=model_id,
                runtime_tools=(runtime_tool,),
                execution_context=context,
            ),
        ):
            if event.type == "text_delta" and event.data:
                raw.append(str(event.data))
            elif event.type == "model_observed":
                actual_model_id = str((event.data or {}).get("model_id") or "") or None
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
                requested_model_id=model_id,
                actual_model_id=actual_model_id or terminal.get("actual_model_id"),
            )
        return submitted

    async def _update_telemetry(
        self,
        request_id: str,
        *,
        raw_text: str,
        cost_usd: float,
        duration_ms: int,
        requested_model_id: str,
        actual_model_id: str | None,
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
                output.requested_model_id = requested_model_id
                output.actual_model_id = actual_model_id
                binding = await session.get(SessionBinding, output.session_binding_id)
                if binding is not None:
                    metadata = json.loads(binding.metadata_json or "{}")
                    binding.metadata_json = json.dumps(
                        {
                            **metadata,
                            "requested_model_id": requested_model_id,
                            "active_model_id": actual_model_id or requested_model_id,
                        }
                    )
                    if binding.external_session_id:
                        provider_session = (
                            await session.execute(
                                select(AgentSession).where(
                                    AgentSession.session_id == binding.external_session_id
                                )
                            )
                        ).scalar_one_or_none()
                        if provider_session is not None:
                            ledger_metadata = json.loads(provider_session.metadata_json or "{}")
                            provider_session.metadata_json = json.dumps(
                                {
                                    **ledger_metadata,
                                    "requested_model_id": requested_model_id,
                                    "active_model_id": actual_model_id or requested_model_id,
                                }
                            )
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
            if run is not None:
                run.state = RunState.FAILED.value
                run.status_reason = "protocol_invalid"
                run.finished_at = run.finished_at or _utcnow()
                run.updated_at = _utcnow()
            request.status = WakeRequestState.FAILED.value
            request.last_error_json = json.dumps({"code": "protocol_invalid"})
            binding = await session.get(SessionBinding, request.target_session_binding_id)
            if binding:
                binding.status = BindingState.SLEEPING.value
                binding.current_request_id = None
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
                    event_type=WorkflowEventType.PROTOCOL_INVALID.value,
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
                request.status = WakeRequestState.RETRY_PENDING.value
                request.available_at = (
                    datetime.now(UTC) + timedelta(seconds=RETRY_BACKOFF_BASE**request.attempt)
                ).isoformat()
            else:
                request.status = WakeRequestState.DEAD_LETTER.value
                exhausted = True
            binding = await session.get(SessionBinding, request.target_session_binding_id)
            if binding:
                binding.status = BindingState.SLEEPING.value
                binding.current_request_id = None
        if exhausted:
            await self._escalate_failure(task_id, source_profile_id, "retry_exhausted")

    async def _escalate_failure(
        self, task_id: str | None, source_profile_id: str | None, reason: str
    ) -> None:
        if task_id is None:
            return
        if source_profile_id == COORDINATOR_PROFILE_ID:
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
    PROTOCOL_LOOP_THRESHOLD = PROTOCOL_LOOP_THRESHOLD  # re-exported for tests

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
                workflow.status = WorkflowState.PAUSED.value
                workflow.updated_at = _utcnow()
            session.add(
                WorkflowEvent(
                    task_id=task_id,
                    event_type=WorkflowEventType.USER_INPUT_REQUIRED.value,
                    state_version=workflow.state_version if workflow else 0,
                    payload_json=json.dumps({"reason": reason}),
                )
            )

    @staticmethod
    def _system_instruction(role_prompt: str) -> str:
        return build_system_instruction(role_prompt)

    @staticmethod
    def _build_prompt(
        request: WakeRequest,
        run: AgentRun,
        snapshot: ContextSnapshot,
        *,
        include_recovery_context: bool = True,
    ) -> str:
        return build_wake_prompt(
            request,
            run,
            snapshot,
            include_recovery_context=include_recovery_context,
        )
