// 共享类型 - 与后端保持一致
// 完整定义见 docs/API.md §12

export type TaskStatus = 'pending' | 'in_progress' | 'done' | 'aborted';
export type WorkItemStatus =
  | 'pending' | 'aligning' | 'planned' | 'executing'
  | 'reviewing' | 'summarizing' | 'done' | 'aborted' | 'replan';
export type MessageType =
  | 'text' | 'instruction' | 'clarification' | 'approval'
  | 'alignment' | 'plan' | 'summary' | 'commit_ref' | 'decision' | 'system';
export type Verdict = 'approve' | 'request_changes' | 'comment' | 'block';
export type Severity = 'low' | 'normal' | 'high' | 'block';
export type Backend = 'claude-code' | 'codex' | 'opencode';
export type ClaudePermissionMode =
  | 'default' | 'acceptEdits' | 'plan' | 'auto' | 'dontAsk' | 'bypassPermissions';
export type AgentRole = 'user' | 'facilitator' | 'planner' | 'writer' | 'reviewer' | 'custom';

export interface Task {
  id: string;
  title: string;
  description: string;
  workspace_path: string;
  group_id: string;
  status: TaskStatus;
  created_by: string;
  created_at: string;
  updated_at: string;
  total_cost_usd: number;
  config: Record<string, any>;
}

export interface WorkItem {
  id: string;
  task_id: string;
  sequence: number;
  title: string;
  description: string;
  status: WorkItemStatus;
  current_writer_profile_id?: string;
  current_writer_role?: string;
  locked_at?: string;
  started_at?: string;
  finished_at?: string;
  approve_count: number;
  reject_count: number;
  block_count: number;
}

export interface Message {
  id: string;
  task_id?: string;
  work_item_id?: string;
  author_id: string;
  author_type: 'user' | 'agent' | 'system';
  type: MessageType;
  content: string;
  mentions: string[];
  attachments: Array<{
    id?: string;
    title: string;
    url: string;
    kind: 'doc' | 'diff' | 'commit' | 'external' | 'image';
  }>;
  parent_id?: string;
  thread_root_id?: string;
  interrupt: boolean;
  commit_sha?: string;
  decision_verdict?: Verdict;
  decision_severity?: Severity;
  created_at: string;
}

export interface AgentProfile {
  id: string;
  display_name: string;
  role: AgentRole;
  backend: Backend;
  capabilities: string[];
  git_user_name: string;
  git_user_email: string;
  system_prompt: string;
  is_builtin: boolean;
  is_active: boolean;
  avatar_emoji?: string;
  color?: string;
  description?: string;
  created_at: string;
  updated_at: string;
}

export interface AgentGroup {
  id: string;
  name: string;
  description: string;
  scenario: string;
  icon?: string;
  is_builtin: boolean;
  members: Array<{
    agent_profile_id: string;
    role_in_group: string;
    display_name?: string;
    avatar_emoji?: string;
  }>;
}

export interface HealthInfo {
  status: string;
  version: string;
  writer_lock_held: boolean;
  active_agents: number;
  available_backends: string[];
  claude_exe_count: number;
  total_cost_usd: number;
}
export interface TaskAgentPermission {
  id: string;
  task_id: string;
  profile_id: string;
  provider: string;
  permission_mode: ClaudePermissionMode;
  updated_at: string;
}

export interface ProviderModel {
  id: string;
  display_name: string;
  description?: string;
  is_default: boolean;
  capabilities?: string[] | Record<string, unknown>;
}

export interface ProviderModelCatalog {
  provider: string;
  models: ProviderModel[];
  fetched_at: string;
  stale: boolean;
}

export interface TaskAgentModel {
  id: string;
  task_id: string;
  profile_id: string;
  provider: string;
  model_id: string;
  updated_at: string;
}
export interface ToolApprovalRequestView {
  id: string;
  task_id: string;
  wake_request_id: string;
  agent_run_id: string;
  session_binding_id: string;
  profile_id: string;
  provider: string;
  tool_name: string;
  tool_input: Record<string, any>;
  tool_use_id: string;
  permission_context: Record<string, any>;
  status: string;
  decision_reason?: string;
  created_at: string;
  decided_at?: string;
}
export interface AgentRunView {
  id: string;
  profile_id: string;
  state: string;
  objective: string;
  status_reason?: string;
  state_version: number;
  reference_agent_run_id?: string;
  inbound_message_id?: string;
  created_at: string;
  updated_at: string;
}

export interface WakeRequestView {
  id: string;
  agent_run_id: string;
  binding_id: string;
  decision_id: string;
  route_message_id?: string;
  status: string;
  attempt: number;
  max_attempts: number;
  repair_count: number;
  lease_owner?: string;
  lease_until?: string;
  last_error?: Record<string, any>;
  created_at: string;
}

export interface A2AMessageView {
  id: string;
  conversation_id: string;
  author_id: string;
  logical_from_id: string;
  logical_to_id: string;
  routed_by_id: string;
  source_run_id?: string;
  source_output_id?: string;
  in_reply_to_id?: string;
  return_to_profile_id?: string;
  kind: string;
  content: string;
  context_refs: string[];
  status: string;
  created_at: string;
}
export interface ControlPlaneView {
  workflow: {
    task_id: string; status: string; phase: string;
    state_version: number; last_progress_at: string;
  };
  session_bindings: Array<Record<string, any>>;
  task_agent_permissions: TaskAgentPermission[];
  task_agent_models: TaskAgentModel[];
  tool_approvals: ToolApprovalRequestView[];
  agent_runs: AgentRunView[];
  wake_requests: WakeRequestView[];
  outputs: Array<{
    id: string; protocol_status: string; result?: Record<string, any>;
    raw_text: string; cost_usd: number; duration_ms: number;
  }>;
  artifacts: Array<{
    id: string; artifact_type: string; name: string; description: string;
    data: Record<string, any>;
  }>;
  decisions: Array<Record<string, any>>;
  a2a_messages: A2AMessageView[];
  events: Array<Record<string, any>>;
}