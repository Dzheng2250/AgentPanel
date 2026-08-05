import { useCallback, useEffect, useState, type ReactNode } from 'react';
import {
  Activity, AlertTriangle, Ban, Check, CheckCircle2, ChevronRight, Cpu, Gauge, Layers,
  Package, RefreshCw, Route, Send, Zap,
} from 'lucide-react';
import { api } from '../../lib/api';
import { useAgentStore } from '../../stores/useAgentStore';
import { toast } from '../../stores/useToastStore';
import type {
  AgentRunView,
  ClaudePermissionMode,
  ControlPlaneView,
  ProviderModelCatalog,
  ToolApprovalRequestView,
  WakeRequestView,
} from '../../types';
import { StatusBadge } from '../ui/StatusBadge';
import { RelTime } from '../ui/RelTime';
import { ListSkeleton } from '../ui/Skeleton';

const PERMISSION_MODES: Array<{ value: ClaudePermissionMode; label: string }> = [
  { value: 'default', label: 'Manual' },
  { value: 'acceptEdits', label: 'Edit automatically' },
  { value: 'plan', label: 'Plan' },
  { value: 'auto', label: 'Auto' },
  { value: 'dontAsk', label: "Don't ask" },
  { value: 'bypassPermissions', label: 'Bypass permissions' },
];

// 统一 section 壳：图标 + 大写标题 + 计数
function CpSection({ icon, title, count, children }: {
  icon: ReactNode;
  title: string;
  count?: number;
  children: ReactNode;
}) {
  return (
    <section className="card overflow-hidden">
      <header className="flex items-center gap-2 px-3 py-2 border-b border-line bg-ink-800/40">
        <span className="text-amber-400/80">{icon}</span>
        <h3 className="font-display text-[11px] font-semibold uppercase tracking-[.14em] text-slate-300">
          {title}
        </h3>
        {typeof count === 'number' && count > 0 && (
          <span className="ml-auto font-mono text-[10px] text-slate-500">{count}</span>
        )}
      </header>
      <div className="p-2.5">{children}</div>
    </section>
  );
}

function Empty({ children }: { children: ReactNode }) {
  return (
    <div className="flex items-center gap-1.5 text-xs text-slate-500 px-1 py-1.5">
      <CheckCircle2 size={12} className="text-slate-600" />
      {children}
    </div>
  );
}

function StatTile({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="bg-ink-900/60 border border-line rounded-md px-2.5 py-2">
      <div className="text-[10px] uppercase tracking-wider text-slate-500">{label}</div>
      <div className="mt-1 text-xs text-slate-200 font-mono">{value}</div>
    </div>
  );
}

export function ControlPlanePanel({ taskId }: { taskId: string }) {
  const { profiles, fetchProfiles } = useAgentStore();
  const [view, setView] = useState<ControlPlaneView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reply, setReply] = useState<Record<string, string>>({});
  const [approvalReason, setApprovalReason] = useState<Record<string, string>>({});
  const [modelCatalogs, setModelCatalogs] = useState<Record<string, ProviderModelCatalog>>({});
  const [modelCatalogLoading, setModelCatalogLoading] = useState<Record<string, boolean>>({});
  const [modelCatalogErrors, setModelCatalogErrors] = useState<Record<string, string>>({});

  const profileName = useCallback((id: string) => {
    const profile = profiles.find(item => item.id === id);
    return profile ? `${profile.display_name} (${profile.id})` : id;
  }, [profiles]);

  const profileOf = useCallback((id: string) => profiles.find(item => item.id === id), [profiles]);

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
      toast.error(`${kind} 失败: ${cause.message}`);
    }
  };

  const updateMode = async (profileId: string, mode: ClaudePermissionMode) => {
    try {
      await api.updateAgentPermission(taskId, profileId, mode);
      await refresh();
    } catch (cause: any) {
      toast.error(`更新权限模式失败: ${cause.message}`);
    }
  };

  const loadModelCatalog = useCallback(async (provider: string, forceRefresh = false) => {
    setModelCatalogLoading(current => ({ ...current, [provider]: true }));
    try {
      const catalog = await api.getProviderModels(provider, forceRefresh);
      setModelCatalogs(current => ({ ...current, [provider]: catalog }));
      setModelCatalogErrors(current => {
        const next = { ...current };
        delete next[provider];
        return next;
      });
    } catch (cause: any) {
      setModelCatalogErrors(current => ({ ...current, [provider]: cause.message }));
      if (forceRefresh) toast.error(`刷新 ${provider} 模型目录失败: ${cause.message}`);
    } finally {
      setModelCatalogLoading(current => ({ ...current, [provider]: false }));
    }
  }, []);

  useEffect(() => {
    if (!view) return;
    const providers = new Set([
      ...view.task_agent_permissions.map(item => item.provider),
      ...(view.task_agent_models || []).map(item => item.provider),
    ]);
    providers.forEach(provider => {
      if (!modelCatalogs[provider] && !modelCatalogLoading[provider] && !modelCatalogErrors[provider]) {
        void loadModelCatalog(provider);
      }
    });
  }, [view, modelCatalogs, modelCatalogLoading, modelCatalogErrors, loadModelCatalog]);

  const updateModel = async (profileId: string, modelId: string) => {
    try {
      await api.updateAgentModel(taskId, profileId, modelId);
      await refresh();
      toast.success('模型配置已更新，将在下个 Turn 生效');
    } catch (cause: any) {
      toast.error(`更新模型失败: ${cause.message}`);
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
      toast.error(`审批失败: ${cause.message}`);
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
      toast.error(`回复失败: ${cause.message}`);
    }
  };

  if (error) {
    return (
      <div className="flex items-start gap-2.5 card border-red-500/30 bg-red-500/[.06] p-3 text-red-300 text-sm">
        <AlertTriangle size={15} className="mt-0.5 flex-shrink-0" />
        <span className="min-w-0 break-all">{error}</span>
      </div>
    );
  }
  if (!view) return <ListSkeleton rows={5} />;

  const pendingApprovals = view.tool_approvals.filter(item => item.status === 'pending');

  return (
    <div className="space-y-3 text-xs animate-fade-in">
      <CpSection icon={<Gauge size={13} />} title="Workflow">
        <div className="grid grid-cols-2 gap-2">
          <StatTile label="状态" value={<StatusBadge status={view.workflow.status} kind="task" size="sm" />} />
          <StatTile label="阶段" value={view.workflow.phase} />
          <StatTile label="版本" value={`v${view.workflow.state_version}`} />
          <StatTile label="进展" value={<RelTime iso={view.workflow.last_progress_at} />} />
        </div>
      </CpSection>

      <CpSection
        icon={<Cpu size={13} />}
        title="角色运行配置"
        count={view.task_agent_permissions.length}
      >
        <div className="space-y-2">
          {view.task_agent_permissions.map(permission => {
            const p = profileOf(permission.profile_id);
            const modelConfig = (view.task_agent_models || []).find(
              item => item.profile_id === permission.profile_id,
            );
            const catalog = modelCatalogs[permission.provider];
            const binding = view.session_bindings.find(
              item => item.profile_id === permission.profile_id,
            );
            const requestedModel = binding?.requested_model_id || modelConfig?.model_id;
            const activeModel = binding?.active_model_id;
            const configuredModelInCatalog = catalog?.models.some(
              model => model.id === modelConfig?.model_id,
            );
            const catalogError = modelCatalogErrors[permission.provider];
            return (
              <div
                key={permission.id}
                className="rounded-md border border-line bg-ink-900/50 p-2.5"
                style={{ borderLeftColor: p?.color || '#64748b', borderLeftWidth: 2 }}
              >
                <div className="mb-1.5 flex items-center gap-1.5 text-slate-200">
                  <span>{p?.avatar_emoji || '🤖'}</span>
                  <span className="truncate">{profileName(permission.profile_id)}</span>
                </div>
                <div className="grid gap-2 sm:grid-cols-2">
                  <label className="block">
                    <span className="mb-1 block text-[10px] uppercase tracking-wider text-slate-500">
                      模型
                    </span>
                    <select
                      className="input text-xs py-1.5"
                      value={modelConfig?.model_id || ''}
                      disabled={!catalog || modelCatalogLoading[permission.provider]}
                      onChange={event => updateModel(permission.profile_id, event.target.value)}
                    >
                      {!catalog && <option value="">正在加载模型…</option>}
                      {catalog && modelConfig?.model_id && !configuredModelInCatalog && (
                        <option value={modelConfig.model_id} disabled>
                          {modelConfig.model_id}（当前配置，不在模型目录）
                        </option>
                      )}
                      {catalog?.models.map(model => (
                        <option key={model.id} value={model.id}>
                          {model.display_name}{model.is_default ? '（默认）' : ''}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="block">
                    <span className="mb-1 block text-[10px] uppercase tracking-wider text-slate-500">
                      权限模式
                    </span>
                    <select
                      className="input text-xs py-1.5"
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
                  </label>
                </div>
                <div className="mt-2 flex items-start justify-between gap-2">
                  <div className="min-w-0 font-mono text-[10px] leading-4 text-slate-600">
                    <div>provider: {permission.provider}</div>
                    <div>requested: {requestedModel || 'default'}</div>
                    <div>active: {activeModel || (binding ? '待确认' : '尚无 Session')}</div>
                    {requestedModel && activeModel && requestedModel !== activeModel && (
                      <div className="text-amber-400/80">模型变更将在下个 Turn 生效</div>
                    )}
                    {catalog?.stale && <div className="text-amber-400/80">正在使用过期模型目录</div>}
                    {catalogError && <div className="break-all text-red-400/80">{catalogError}</div>}
                  </div>
                  <button
                    type="button"
                    className="btn btn-ghost shrink-0 px-2 py-1 text-[10px]"
                    disabled={modelCatalogLoading[permission.provider]}
                    onClick={() => loadModelCatalog(permission.provider, true)}
                    title="从本地 Claude Code 刷新可用模型"
                  >
                    <RefreshCw
                      size={11}
                      className={modelCatalogLoading[permission.provider] ? 'animate-spin' : ''}
                    />
                    刷新
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </CpSection>
      <CpSection icon={<Activity size={13} />} title="待审批工具调用" count={pendingApprovals.length}>
        {pendingApprovals.length === 0 ? (
          <Empty>暂无待审批工具调用</Empty>
        ) : (
          <div className="space-y-2">
            {pendingApprovals.map(approval => (
              <div
                key={approval.id}
                className="rounded-md border border-amber-500/40 bg-amber-500/[.04] shadow-glow-amber p-2.5"
              >
                <div className="flex justify-between gap-2 items-center">
                  <span className="font-medium text-slate-100 truncate">
                    {profileName(approval.profile_id)}
                  </span>
                  <span className="badge bg-amber-500/10 text-amber-300 border-amber-500/25">
                    <span className="relative flex w-1.5 h-1.5">
                      <span className="absolute inline-flex h-full w-full rounded-full bg-amber-400 animate-ping-dot" />
                      <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-amber-400" />
                    </span>
                    pending
                  </span>
                </div>
                <div className="mt-1.5 flex items-center gap-1.5">
                  <span className="text-slate-500">工具</span>
                  <code className="code-block px-1.5 py-0.5 text-amber-200/90">{approval.tool_name}</code>
                </div>
                <div className="mt-1 font-mono text-[10px] text-slate-600">
                  wake: {approval.wake_request_id.slice(0, 8)}
                </div>
                <pre className="code-block mt-2 max-h-40 overflow-auto p-2 whitespace-pre-wrap">
                  {JSON.stringify(approval.tool_input, null, 2)}
                </pre>
                <input
                  className="input mt-2 text-xs py-1.5"
                  value={approvalReason[approval.id] || ''}
                  onChange={event => setApprovalReason(current => ({
                    ...current,
                    [approval.id]: event.target.value,
                  }))}
                  placeholder="审批原因（可选）"
                />
                <div className="mt-2 flex gap-2">
                  <button
                    className="btn btn-primary px-2.5 py-1 text-xs"
                    onClick={() => decideApproval(approval, true)}
                  >
                    <Check size={12} /> 允许
                  </button>
                  <button
                    className="btn btn-danger px-2.5 py-1 text-xs"
                    onClick={() => decideApproval(approval, false)}
                  >
                    <Ban size={12} /> 拒绝
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </CpSection>

      <CpSection icon={<Route size={13} />} title="A2A Message Routes" count={view.a2a_messages.length}>
        <div className="space-y-1.5">
          {view.a2a_messages.length === 0 ? (
            <Empty>暂无路由消息</Empty>
          ) : (
            view.a2a_messages.map(message => (
              <details key={message.id} className="group rounded-md border border-line bg-ink-900/50 overflow-hidden">
                <summary className="cursor-pointer list-none flex items-center gap-1.5 px-2.5 py-2 text-slate-300 hover:bg-white/[.03] transition-colors">
                  <ChevronRight size={12} className="text-slate-600 transition-transform duration-150 group-open:rotate-90 flex-shrink-0" />
                  <span className="badge bg-ink-800 border-line text-slate-400 flex-shrink-0">{message.kind}</span>
                  <span className="font-mono text-[10px] text-slate-500 truncate">
                    {message.logical_from_id} → {message.logical_to_id}
                  </span>
                </summary>
                <div className="px-2.5 pb-2.5">
                  <div className="whitespace-pre-wrap text-slate-400 leading-relaxed">{message.content}</div>
                  <div className="mt-2 font-mono text-[10px] text-slate-600">
                    conversation {message.conversation_id.slice(0, 8)}
                    {message.in_reply_to_id && ` · reply ${message.in_reply_to_id.slice(0, 8)}`}
                    {message.return_to_profile_id && ` · return ${message.return_to_profile_id}`}
                  </div>
                </div>
              </details>
            ))
          )}
        </div>
      </CpSection>

      <CpSection icon={<Zap size={13} />} title="Agent Runs" count={view.agent_runs.length}>
        <div className="space-y-2">
          {view.agent_runs.length === 0 ? (
            <Empty>暂无 Agent Run</Empty>
          ) : (
            view.agent_runs.map(run => (
              <div key={run.id} className="rounded-md border border-line bg-ink-900/50 p-2.5">
                <div className="flex justify-between items-center gap-2">
                  <span className="font-medium text-slate-200 truncate">{profileName(run.profile_id)}</span>
                  <StatusBadge status={run.state} kind="run" size="sm" />
                </div>
                <div className="mt-1 text-slate-400 leading-relaxed">{run.objective}</div>
                {run.status_reason && (
                  <div className="mt-1 text-amber-300">{run.status_reason}</div>
                )}
                {(run.state === 'input_required' || run.state === 'auth_required') && (
                  <div className="mt-2 flex gap-1.5">
                    <input
                      className="input min-w-0 flex-1 text-xs py-1.5"
                      value={reply[run.id] || ''}
                      onChange={event =>
                        setReply(current => ({ ...current, [run.id]: event.target.value }))
                      }
                      placeholder="回复该 AgentRun"
                      onKeyDown={e => { if (e.key === 'Enter') sendInput(run); }}
                    />
                    <button
                      className="btn btn-primary px-2.5 py-1 text-xs"
                      onClick={() => sendInput(run)}
                      title="发送"
                    >
                      <Send size={12} />
                    </button>
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      </CpSection>

      <CpSection icon={<Zap size={13} />} title="Wake Requests" count={view.wake_requests.length}>
        <div className="space-y-1.5">
          {view.wake_requests.length === 0 ? (
            <Empty>暂无 Wake Request</Empty>
          ) : (
            view.wake_requests.map(request => (
              <details key={request.id} className="group rounded-md border border-line bg-ink-900/50 overflow-hidden">
                <summary className="cursor-pointer list-none flex items-center gap-1.5 px-2.5 py-2 hover:bg-white/[.03] transition-colors">
                  <ChevronRight size={12} className="text-slate-600 transition-transform duration-150 group-open:rotate-90 flex-shrink-0" />
                  <span className={`badge ${
                    request.status === 'completed' ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/25'
                    : request.status === 'failed' || request.status === 'dead_letter' ? 'bg-red-500/10 text-red-300 border-red-500/25'
                    : 'bg-slate-500/10 text-slate-400 border-slate-500/25'
                  }`}>
                    {request.status}
                  </span>
                  <span className="font-mono text-[10px] text-slate-500">
                    {request.id.slice(0, 8)} · attempt {request.attempt}/{request.max_attempts}
                  </span>
                </summary>
                <div className="px-2.5 pb-2.5">
                  <pre className="code-block overflow-auto p-2 whitespace-pre-wrap">
                    {JSON.stringify(request.last_error, null, 2)}
                  </pre>
                  <div className="mt-2 flex gap-1.5">
                    {['failed', 'dead_letter', 'retry_pending'].includes(request.status) && (
                      <button className="btn btn-ghost px-2 py-1 text-xs" onClick={() => action(request, 'retry')}>
                        Retry
                      </button>
                    )}
                    {!['completed', 'canceled'].includes(request.status) && (
                      <button className="btn btn-ghost px-2 py-1 text-xs" onClick={() => action(request, 'cancel')}>
                        Cancel
                      </button>
                    )}
                    {['failed', 'dead_letter', 'canceled'].includes(request.status) && (
                      <button className="btn btn-ghost px-2 py-1 text-xs" onClick={() => action(request, 'replay')}>
                        Replay
                      </button>
                    )}
                  </div>
                </div>
              </details>
            ))
          )}
        </div>
      </CpSection>

      <CpSection
        icon={<Layers size={13} />}
        title="Outputs & Artifacts"
        count={view.outputs.length + view.artifacts.length}
      >
        <div className="space-y-1.5">
          {view.outputs.length === 0 && view.artifacts.length === 0 ? (
            <Empty>暂无输出与制品</Empty>
          ) : (
            <>
              {view.outputs.map(output => (
                <details key={output.id} className="group rounded-md border border-line bg-ink-900/50 overflow-hidden">
                  <summary className="cursor-pointer list-none flex items-center gap-1.5 px-2.5 py-2 font-mono text-[10px] hover:bg-white/[.03] transition-colors">
                    <ChevronRight size={12} className="text-slate-600 transition-transform duration-150 group-open:rotate-90 flex-shrink-0" />
                    <span className="text-slate-300">{output.protocol_status}</span>
                    <span className="text-amber-300/90">${output.cost_usd.toFixed(4)}</span>
                    <span className="text-slate-600">{output.duration_ms}ms</span>
                  </summary>
                  <pre className="code-block mx-2.5 mb-2.5 overflow-auto p-2 whitespace-pre-wrap">
                    {JSON.stringify(output.result, null, 2)}
                  </pre>
                </details>
              ))}
              {view.artifacts.map(artifact => (
                <div key={artifact.id} className="flex items-start gap-2 rounded-md border border-line bg-ink-900/50 p-2.5">
                  <Package size={14} className="text-slate-500 mt-0.5 flex-shrink-0" />
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span className="badge bg-ink-800 border-line text-slate-400">{artifact.artifact_type}</span>
                      <span className="font-mono text-slate-200 truncate">{artifact.name}</span>
                    </div>
                    <div className="mt-0.5 text-slate-500">{artifact.description}</div>
                  </div>
                </div>
              ))}
            </>
          )}
        </div>
      </CpSection>
    </div>
  );
}
