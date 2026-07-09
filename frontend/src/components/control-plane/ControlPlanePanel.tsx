import { useCallback, useEffect, useState } from 'react';
import { api } from '../../lib/api';
import { useAgentStore } from '../../stores/useAgentStore';
import type {
  AgentRunView,
  ClaudePermissionMode,
  ControlPlaneView,
  ToolApprovalRequestView,
  WakeRequestView,
} from '../../types';

const PERMISSION_MODES: Array<{ value: ClaudePermissionMode; label: string }> = [
  { value: 'default', label: 'Manual' },
  { value: 'acceptEdits', label: 'Edit automatically' },
  { value: 'plan', label: 'Plan' },
  { value: 'auto', label: 'Auto' },
  { value: 'dontAsk', label: "Don't ask" },
  { value: 'bypassPermissions', label: 'Bypass permissions' },
];

export function ControlPlanePanel({ taskId }: { taskId: string }) {
  const { profiles, fetchProfiles } = useAgentStore();
  const [view, setView] = useState<ControlPlaneView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reply, setReply] = useState<Record<string, string>>({});
  const [approvalReason, setApprovalReason] = useState<Record<string, string>>({});

  const profileName = useCallback((id: string) => {
    const profile = profiles.find(item => item.id === id);
    return profile ? `${profile.display_name} (${profile.id})` : id;
  }, [profiles]);

  const refresh = useCallback(async () => {
    try {
      setView(await api.getControlPlane(taskId));
      setError(null);
    } catch (cause: any) {
      setError(cause.message);
    }
  }, [taskId]);

  useEffect(() => {
    fetchProfiles();
  }, [fetchProfiles]);

  useEffect(() => {
    refresh();
    const timer = window.setInterval(refresh, 5000);
    const onUpdate = (event: Event) => {
      const detail = (event as CustomEvent).detail;
      if (!detail?.task_id || detail.task_id === taskId) refresh();
    };
    window.addEventListener('control-plane-updated', onUpdate);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('control-plane-updated', onUpdate);
    };
  }, [refresh, taskId]);

  const action = async (request: WakeRequestView, kind: 'retry' | 'cancel' | 'replay') => {
    try {
      if (kind === 'retry') await api.retryWakeRequest(request.id);
      if (kind === 'cancel') await api.cancelWakeRequest(request.id);
      if (kind === 'replay') await api.replayWakeRequest(request.id);
      await refresh();
    } catch (cause: any) {
      alert(`${kind} 失败: ${cause.message}`);
    }
  };

  const updateMode = async (profileId: string, mode: ClaudePermissionMode) => {
    try {
      await api.updateAgentPermission(taskId, profileId, mode);
      await refresh();
    } catch (cause: any) {
      alert(`更新权限模式失败: ${cause.message}`);
    }
  };

  const decideApproval = async (approval: ToolApprovalRequestView, approved: boolean) => {
    try {
      const reason = approvalReason[approval.id] || '';
      if (approved) await api.approveToolApproval(approval.id, reason);
      else await api.denyToolApproval(approval.id, reason);
      setApprovalReason(current => ({ ...current, [approval.id]: '' }));
      await refresh();
    } catch (cause: any) {
      alert(`审批失败: ${cause.message}`);
    }
  };

  const sendInput = async (run: AgentRunView) => {
    const content = reply[run.id]?.trim();
    if (!content) return;
    try {
      await api.replyToAgentRun(run.id, content);
      setReply(current => ({ ...current, [run.id]: '' }));
      await refresh();
    } catch (cause: any) {
      alert(`回复失败: ${cause.message}`);
    }
  };

  if (error) return <div className="text-red-400 text-sm">{error}</div>;
  if (!view) return <div className="text-slate-500 text-sm">加载控制面...</div>;

  const pendingApprovals = view.tool_approvals.filter(item => item.status === 'pending');

  return (
    <div className="space-y-4 text-xs">
      <section className="card">
        <div className="font-semibold text-slate-200">Workflow</div>
        <div className="mt-2 grid grid-cols-2 gap-2 text-slate-400">
          <span>状态：{view.workflow.status}</span>
          <span>阶段：{view.workflow.phase}</span>
          <span>版本：{view.workflow.state_version}</span>
          <span>进展：{new Date(view.workflow.last_progress_at).toLocaleString()}</span>
        </div>
      </section>

      <section>
        <h3 className="mb-2 font-semibold text-slate-300">角色权限</h3>
        <div className="space-y-2">
          {view.task_agent_permissions.map(permission => (
            <div key={permission.id} className="card">
              <div className="mb-2 text-slate-200">{profileName(permission.profile_id)}</div>
              <select
                className="input text-xs"
                value={permission.permission_mode}
                onChange={event => updateMode(
                  permission.profile_id,
                  event.target.value as ClaudePermissionMode,
                )}
              >
                {PERMISSION_MODES.map(mode => (
                  <option key={mode.value} value={mode.value}>{mode.label}</option>
                ))}
              </select>
              <div className="mt-1 text-slate-600">provider: {permission.provider}</div>
            </div>
          ))}
        </div>
      </section>

      <section>
        <h3 className="mb-2 font-semibold text-slate-300">待审批工具调用</h3>
        {pendingApprovals.length === 0 ? (
          <div className="card text-slate-500">暂无待审批工具调用</div>
        ) : (
          <div className="space-y-2">
            {pendingApprovals.map(approval => (
              <div key={approval.id} className="card border-yellow-700/60">
                <div className="flex justify-between gap-2">
                  <span className="font-medium text-slate-100">{profileName(approval.profile_id)}</span>
                  <span className="text-yellow-300">pending</span>
                </div>
                <div className="mt-1 text-slate-300">工具：{approval.tool_name}</div>
                <div className="mt-1 text-slate-500">WakeRequest: {approval.wake_request_id.slice(0, 8)}</div>
                <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap rounded bg-slate-950 p-2 text-slate-400">
                  {JSON.stringify(approval.tool_input, null, 2)}
                </pre>
                <input
                  className="input mt-2 text-xs"
                  value={approvalReason[approval.id] || ''}
                  onChange={event => setApprovalReason(current => ({
                    ...current,
                    [approval.id]: event.target.value,
                  }))}
                  placeholder="审批原因（可选）"
                />
                <div className="mt-2 flex gap-2">
                  <button className="btn btn-primary text-xs" onClick={() => decideApproval(approval, true)}>
                    允许
                  </button>
                  <button className="btn btn-ghost text-xs" onClick={() => decideApproval(approval, false)}>
                    拒绝
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section>
        <h3 className="mb-2 font-semibold text-slate-300">A2A Message Routes</h3>
        <div className="space-y-2">
          {view.a2a_messages.map(message => (
            <details key={message.id} className="card">
              <summary className="cursor-pointer text-slate-300">
                {message.kind} · {message.logical_from_id} → {message.logical_to_id}
              </summary>
              <div className="mt-2 whitespace-pre-wrap text-slate-400">{message.content}</div>
              <div className="mt-2 text-slate-600">
                conversation {message.conversation_id.slice(0, 8)}
                {message.in_reply_to_id && ` · reply ${message.in_reply_to_id.slice(0, 8)}`}
                {message.return_to_profile_id && ` · return ${message.return_to_profile_id}`}
              </div>
            </details>
          ))}
        </div>
      </section>

      <section>
        <h3 className="mb-2 font-semibold text-slate-300">Agent Runs</h3>
        <div className="space-y-2">
          {view.agent_runs.map(run => (
            <div key={run.id} className="card">
              <div className="flex justify-between">
                <span className="font-medium text-slate-200">{profileName(run.profile_id)}</span>
                <span className="text-blue-300">{run.state}</span>
              </div>
              <div className="mt-1 text-slate-400">{run.objective}</div>
              {run.status_reason && (
                <div className="mt-1 text-yellow-300">{run.status_reason}</div>
              )}
              {(run.state === 'input_required' || run.state === 'auth_required') && (
                <div className="mt-2 flex gap-2">
                  <input
                    className="input min-w-0 flex-1 text-xs"
                    value={reply[run.id] || ''}
                    onChange={event =>
                      setReply(current => ({ ...current, [run.id]: event.target.value }))
                    }
                    placeholder="回复该 AgentRun"
                  />
                  <button className="btn btn-primary text-xs" onClick={() => sendInput(run)}>
                    发送
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      </section>

      <section>
        <h3 className="mb-2 font-semibold text-slate-300">Wake Requests</h3>
        <div className="space-y-2">
          {view.wake_requests.map(request => (
            <details key={request.id} className="card">
              <summary className="cursor-pointer">
                <span className="text-slate-200">{request.status}</span>
                <span className="ml-2 text-slate-500">
                  {request.id.slice(0, 8)} · attempt {request.attempt}/{request.max_attempts}
                </span>
              </summary>
              <pre className="mt-2 overflow-auto whitespace-pre-wrap text-slate-500">
                {JSON.stringify(request.last_error, null, 2)}
              </pre>
              <div className="mt-2 flex gap-2">
                {['failed', 'dead_letter', 'retry_pending'].includes(request.status) && (
                  <button className="btn btn-ghost text-xs" onClick={() => action(request, 'retry')}>
                    Retry
                  </button>
                )}
                {!['completed', 'canceled'].includes(request.status) && (
                  <button className="btn btn-ghost text-xs" onClick={() => action(request, 'cancel')}>
                    Cancel
                  </button>
                )}
                {['failed', 'dead_letter', 'canceled'].includes(request.status) && (
                  <button className="btn btn-ghost text-xs" onClick={() => action(request, 'replay')}>
                    Replay
                  </button>
                )}
              </div>
            </details>
          ))}
        </div>
      </section>

      <section>
        <h3 className="mb-2 font-semibold text-slate-300">Outputs & Artifacts</h3>
        {view.outputs.map(output => (
          <details key={output.id} className="card mb-2">
            <summary className="cursor-pointer text-slate-300">
              {output.protocol_status} · ${output.cost_usd.toFixed(4)}
            </summary>
            <pre className="mt-2 overflow-auto whitespace-pre-wrap text-slate-400">
              {JSON.stringify(output.result, null, 2)}
            </pre>
          </details>
        ))}
        {view.artifacts.map(artifact => (
          <div key={artifact.id} className="card mb-2">
            <div className="text-slate-200">{artifact.artifact_type}: {artifact.name}</div>
            <div className="text-slate-500">{artifact.description}</div>
          </div>
        ))}
      </section>
    </div>
  );
}