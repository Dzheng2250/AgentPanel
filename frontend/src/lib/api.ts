// REST API client

import type {
  Task, WorkItem, Message, AgentProfile, AgentGroup, HealthInfo, ControlPlaneView,
  ClaudePermissionMode, TaskAgentPermission, TaskAgentModel, ProviderModelCatalog,
  ToolApprovalRequestView,
} from '../types';

const BASE = '/api';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`${res.status} ${res.statusText}: ${text}`);
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

export const api = {
  // Health
  health: () => request<HealthInfo>('/health'),

  // Tasks
  listTasks: (status?: string) =>
    request<Task[]>(`/tasks${status ? `?status=${status}` : ''}`),
  getTask: (id: string) => request<Task>(`/tasks/${id}`),
  getTaskFull: (id: string) =>
    request<{ task: Task; work_items: WorkItem[]; messages: Message[] }>(`/tasks/${id}/full`),
  createTask: (body: {
    title: string; description: string; workspace_path: string;
    group_id?: string; config?: Record<string, any>;
  }) => request<Task>('/tasks', { method: 'POST', body: JSON.stringify(body) }),
  abortTask: (id: string) => request<void>(`/tasks/${id}/abort`, { method: 'POST' }),
  deleteTask: (id: string) => request<void>(`/tasks/${id}`, { method: 'DELETE' }),

  // Work items
  getWorkItem: (id: string) => request<WorkItem>(`/work-items/${id}`),
  claimWorkItem: (id: string, body: { agent_profile_id: string; session_id: string }) =>
    request<{ lock_acquired: boolean; lock_token: string }>(
      `/work-items/${id}/claim`, { method: 'POST', body: JSON.stringify(body) }
    ),
  releaseWorkItem: (id: string) =>
    request<void>(`/work-items/${id}/release`, { method: 'POST' }),
  heartbeatWorkItem: (id: string) =>
    request<void>(`/work-items/${id}/heartbeat`, { method: 'POST' }),
  commitWorkItem: (id: string, body: {
    what: string; why: string; how: string;
    files_changed?: any[]; commit_sha?: string;
    cost_usd?: number; duration_ms?: number;
  }) => request<{ ok: boolean }>(
    `/work-items/${id}/commit`, { method: 'POST', body: JSON.stringify(body) }
  ),
  submitDecision: (id: string, body: {
    reviewer_profile_id: string; reviewer_session_id: string;
    verdict: string; severity?: string; text?: string; commit_sha?: string;
  }) => request<{ ok: boolean }>(
    `/work-items/${id}/decision`, { method: 'POST', body: JSON.stringify(body) }
  ),
  submitSummary: (id: string, body: { summary: string }) =>
    request<{ ok: boolean }>(`/work-items/${id}/summary`, {
      method: 'POST', body: JSON.stringify(body),
    }),

  // Messages
  listMessages: (params: { task_id?: string; work_item_id?: string }) => {
    const q = new URLSearchParams(params as any).toString();
    return request<{ messages: Message[] }>(`/messages?${q}`);
  },
  postMessage: (body: Partial<Message> & { content: string }) =>
    request<Message>('/messages', { method: 'POST', body: JSON.stringify(body) }),

  // Agents
  listProfiles: (role?: string) =>
    request<AgentProfile[]>(`/agents/profiles${role ? `?role=${role}` : ''}`),
  getProfile: (id: string) => request<AgentProfile>(`/agents/profiles/${id}`),
  createProfile: (body: Partial<AgentProfile> & { id: string; display_name: string }) =>
    request<AgentProfile>('/agents/profiles', { method: 'POST', body: JSON.stringify(body) }),
  deleteProfile: (id: string) =>
    request<void>(`/agents/profiles/${id}`, { method: 'DELETE' }),

  listGroups: () => request<AgentGroup[]>('/agents/groups'),
  getGroup: (id: string) => request<AgentGroup>(`/agents/groups/${id}`),
  createGroup: (body: { id: string; name: string; description?: string; scenario?: string; icon?: string; members?: string[] }) =>
    request<AgentGroup>('/agents/groups', { method: 'POST', body: JSON.stringify(body) }),
  deleteGroup: (id: string) =>
    request<void>(`/agents/groups/${id}`, { method: 'DELETE' }),
  addGroupMember: (groupId: string, body: { agent_profile_id: string; role_in_group?: string }) =>
    request<{ ok: boolean }>(`/agents/groups/${groupId}/members`, {
      method: 'POST', body: JSON.stringify(body),
    }),
  removeGroupMember: (groupId: string, agentId: string) =>
    request<void>(`/agents/groups/${groupId}/members/${agentId}`, { method: 'DELETE' }),

  // A2A Control Plane
  getControlPlane: (taskId: string) =>
    request<ControlPlaneView>(`/tasks/${taskId}/control-plane`),
  getAgentRun: (runId: string) => request<Record<string, any>>(`/agent-runs/${runId}`),
  replyToAgentRun: (runId: string, content: string) =>
    request<{ wake_request_id: string }>(`/agent-runs/${runId}/messages`, {
      method: 'POST', body: JSON.stringify({ content }),
    }),
  retryWakeRequest: (requestId: string) =>
    request<Record<string, any>>(`/wake-requests/${requestId}/retry`, { method: 'POST' }),
  cancelWakeRequest: (requestId: string) =>
    request<Record<string, any>>(`/wake-requests/${requestId}/cancel`, { method: 'POST' }),
  replayWakeRequest: (requestId: string) =>
    request<Record<string, any>>(`/wake-requests/${requestId}/replay`, { method: 'POST' }),

  getAgentPermissions: (taskId: string) =>
    request<TaskAgentPermission[]>(`/tasks/${taskId}/agent-permissions`),
  updateAgentPermission: (taskId: string, profileId: string, permissionMode: ClaudePermissionMode) =>
    request<TaskAgentPermission>(`/tasks/${taskId}/agent-permissions/${profileId}`, {
      method: 'PATCH', body: JSON.stringify({ permission_mode: permissionMode }),
    }),
  getProviderModels: (provider: string, refresh = false) =>
    request<ProviderModelCatalog>(
      `/providers/${encodeURIComponent(provider)}/models${refresh ? '?refresh=true' : ''}`,
    ),
  getAgentModels: (taskId: string) =>
    request<TaskAgentModel[]>(`/tasks/${taskId}/agent-models`),
  updateAgentModel: (taskId: string, profileId: string, modelId: string) =>
    request<TaskAgentModel>(`/tasks/${taskId}/agent-models/${profileId}`, {
      method: 'PATCH', body: JSON.stringify({ model_id: modelId }),
    }),
  getToolApprovals: (taskId: string) =>
    request<ToolApprovalRequestView[]>(`/tasks/${taskId}/tool-approvals`),
  approveToolApproval: (approvalId: string, reason = '') =>
    request<Record<string, any>>(`/tool-approvals/${approvalId}/approve`, {
      method: 'POST', body: JSON.stringify({ reason }),
    }),
  denyToolApproval: (approvalId: string, reason = '') =>
    request<Record<string, any>>(`/tool-approvals/${approvalId}/deny`, {
      method: 'POST', body: JSON.stringify({ reason }),
    }),
  // Logs
  getLogs: (maxLines = 200, level?: string) => {
    const q = new URLSearchParams();
    q.set('max_lines', String(maxLines));
    if (level) q.set('level', level);
    return request<{ count: number; entries: Array<{ ts: string; level: string; msg: string; [k: string]: any }> }>(
      `/logs?${q.toString()}`
    );
  },
  getLogFiles: () => request<{ files: Array<{ name: string; size_bytes: number; modified_at: string }> }>('/logs/files'),
};