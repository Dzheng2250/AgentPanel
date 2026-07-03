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