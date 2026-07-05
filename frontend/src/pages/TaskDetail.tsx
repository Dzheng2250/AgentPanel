import { useEffect, useState, useRef } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useTaskStore } from '../stores/useTaskStore';
import { useAgentStore } from '../stores/useAgentStore';
import { useWebSocket } from '../hooks/useWebSocket';
import { wsClient } from '../lib/ws';
import { api } from '../lib/api';
import type { WorkItem, Message, AgentGroup } from '../types';
import { ControlPlanePanel } from '../components/control-plane/ControlPlanePanel';

const ROLE_COLORS: Record<string, string> = {
  'user': '#94a3b8',
  'coordinator': '#f59e0b',
  'architect': '#8b5cf6',
  'product-owner': '#ec4899',
  'backend-impl': '#3b82f6',
  'frontend-impl': '#10b981',
  'data-impl': '#0ea5e9',
  'devops-impl': '#f97316',
  'code-reviewer': '#06b6d4',
  'security-reviewer': '#dc2626',
  'test-reviewer': '#7c3aed',
  'docs-reviewer': '#a855f7',
};

const STATUS_LABELS: Record<WorkItem['status'], string> = {
  pending: '⏳ 待开始',
  aligning: '💬 对齐中',
  planned: '📝 已规划',
  executing: '⚙️ 执行中',
  reviewing: '🔍 评审中',
  summarizing: '📋 总结中',
  done: '✅ 完成',
  aborted: '❌ 终止',
  replan: '🔄 重新规划',
};

export function TaskDetail() {
  useWebSocket();
  const { taskId } = useParams<{ taskId: string }>();
  const { current, fetchOne, abort, remove } = useTaskStore();
  const { profiles, groups, fetchProfiles, fetchGroups } = useAgentStore();
  const navigate = useNavigate();
  const [content, setContent] = useState('');
  const [mentions, setMentions] = useState<string[]>([]);
  const [showMentions, setShowMentions] = useState(false);
  const [rightTab, setRightTab] = useState<'work-items' | 'control-plane'>('work-items');
  const messagesEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (taskId) fetchOne(taskId);
    fetchProfiles();
    fetchGroups();
  }, [taskId, fetchOne, fetchProfiles, fetchGroups]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [current?.messages.length]);

  const send = async () => {
    if (!content.trim() || !taskId) return;
    try {
      await api.postMessage({
        task_id: taskId, type: 'instruction', content, mentions,
      });
      setContent(''); setMentions([]);
    } catch (e: any) {
      alert(`发送失败: ${e.message}`);
    }
  };

  const onAbort = async () => {
    if (!taskId) return;
    if (!confirm(`终止任务 "${current?.task.title}"?`)) return;
    try {
      await abort(taskId);
    } catch (e: any) {
      alert(`终止失败: ${e.message}`);
    }
  };

  const onDelete = async () => {
    if (!taskId) return;
    if (!confirm(`删除任务 "${current?.task.title}"?\n这将一并删除其下所有 work items 和消息。\n此操作不可恢复。`)) return;
    try {
      await remove(taskId);
      navigate('/tasks');
    } catch (e: any) {
      alert(`删除失败: ${e.message}`);
    }
  };

  if (!current) {
    return <div className="p-6 text-slate-500">加载中...</div>;
  }

  const profileById = (id: string) => profiles.find(p => p.id === id);
  const colorFor = (id: string) =>
    profileById(id)?.color || ROLE_COLORS[id] || '#64748b';
  const avatarFor = (id: string) =>
    profileById(id)?.avatar_emoji || (id === 'user' ? '🧑' : '🤖');

  // 当前任务所属组 + 组内成员
  const currentGroup: AgentGroup | undefined = current
    ? groups.find(g => g.id === current.task.group_id)
    : undefined;
  const groupMemberIds = new Set(currentGroup?.members.map(m => m.agent_profile_id) || []);
  const mentionableProfiles = current
    ? profiles.filter(p => p.id !== 'user' && groupMemberIds.has(p.id))
    : profiles.filter(p => p.id !== 'user');

  return (
    <div className="flex h-full">
      {/* Left: timeline + composer */}
      <div className="flex-1 flex flex-col border-r border-slate-800">
        <div className="px-6 py-4 border-b border-slate-800">
          <div className="flex items-start justify-between gap-3">
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2">
                <h1 className="text-xl font-bold text-slate-100">{current.task.title}</h1>
                {currentGroup && (
                  <span
                    className="badge text-xs"
                    style={{ backgroundColor: '#1e293b', color: '#cbd5e1' }}
                    title={`当前任务的协作组：${currentGroup.name}`}
                  >
                    {currentGroup.icon} {currentGroup.name}
                  </span>
                )}
              </div>
              <p className="text-slate-500 text-sm mt-1">{current.task.description}</p>
            </div>
            <div className="flex gap-2 flex-shrink-0">
              {current.task.status !== 'aborted' && current.task.status !== 'done' && (
                <button
                  onClick={onAbort}
                  className="text-xs px-3 py-1.5 bg-yellow-900/60 hover:bg-yellow-800 text-yellow-100 rounded"
                  title="终止任务"
                >
                  ⏸ 终止
                </button>
              )}
              <button
                onClick={onDelete}
                className="text-xs px-3 py-1.5 bg-red-900/60 hover:bg-red-800 text-red-100 rounded"
                title="删除任务（不可恢复）"
              >
                🗑 删除
              </button>
            </div>
          </div>
        </div>

        <div className="flex-1 overflow-auto p-6 space-y-3">
          {current.messages.length === 0 ? (
            <div className="text-slate-500 text-center py-12">还没有消息</div>
          ) : (
            current.messages.map(m => (
              <MessageBubble
                key={m.id}
                msg={m}
                color={colorFor(m.author_id)}
                avatar={avatarFor(m.author_id)}
                displayName={profileById(m.author_id)?.display_name || m.author_id}
              />
            ))
          )}
          <div ref={messagesEndRef} />
        </div>

        <div className="border-t border-slate-800 p-4">
          {showMentions && (
            <div className="mb-2 flex flex-wrap gap-1">
              {mentionableProfiles.filter(p => p.id !== mentions.find(m => m === p.id)).map(p => (
                <button
                  key={p.id}
                  className="badge text-xs"
                  style={{ backgroundColor: p.color || '#475569' }}
                  onClick={() => {
                    setMentions([...mentions, p.id]);
                    setShowMentions(false);
                  }}
                >
                  {p.avatar_emoji} {p.display_name}
                </button>
              ))}
              {currentGroup && (
                <span className="ml-2 text-xs text-slate-500 self-center">
                  （仅 {currentGroup.icon} {currentGroup.name} 的成员）
                </span>
              )}
            </div>
          )}
          <div className="flex gap-2">
            <button
              className="btn btn-ghost"
              onClick={() => setShowMentions(!showMentions)}
              title="@ mention"
            >@</button>
            <input
              className="input flex-1"
              value={content}
              onChange={e => setContent(e.target.value)}
              onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }}}
              placeholder="发消息... Enter 发送, Shift+Enter 换行"
            />
            <button className="btn btn-primary" onClick={send}>发送</button>
          </div>
          {mentions.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1">
              {mentions.map(id => (
                <span key={id} className="badge bg-blue-900 text-blue-300 text-xs">
                  @{profileById(id)?.display_name || id}
                  <button className="ml-1" onClick={() => setMentions(mentions.filter(m => m !== id))}>×</button>
                </span>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Right: work items and control-plane tabs */}
      <div className="w-80 p-4 overflow-auto">
        <div className="mb-4 flex rounded bg-slate-900 p-1">
          <button
            className={`flex-1 rounded px-2 py-1.5 text-xs ${rightTab === 'work-items' ? 'bg-slate-700 text-white' : 'text-slate-400'}`}
            onClick={() => setRightTab('work-items')}
          >
            Work Items
          </button>
          <button
            className={`flex-1 rounded px-2 py-1.5 text-xs ${rightTab === 'control-plane' ? 'bg-slate-700 text-white' : 'text-slate-400'}`}
            onClick={() => setRightTab('control-plane')}
          >
            Control Plane
          </button>
        </div>
        {rightTab === 'work-items' ? (
          <div className="space-y-2">
            {current.work_items.length === 0 ? (
              <div className="text-slate-500 text-sm">暂无 WI</div>
            ) : (
              current.work_items
                .sort((a, b) => a.sequence - b.sequence)
                .map(wi => <WorkItemCard key={wi.id} wi={wi} />)
            )}
          </div>
        ) : (
          taskId && <ControlPlanePanel taskId={taskId} />
        )}
      </div>
    </div>
  );
}

function MessageBubble({ msg, color, avatar, displayName }: {
  msg: Message; color: string; avatar: string; displayName: string;
}) {
  const isUser = msg.author_type === 'user';
  const isSystem = msg.author_type === 'system';
  const isDecision = msg.type === 'decision';

  const decisionColor = msg.decision_verdict === 'approve' ? 'text-green-400'
    : msg.decision_verdict === 'block' ? 'text-red-500'
    : msg.decision_verdict === 'request_changes' ? 'text-yellow-400'
    : 'text-slate-400';

  return (
    <div className="flex gap-3">
      <div
        className="w-9 h-9 rounded-full flex items-center justify-center text-lg flex-shrink-0"
        style={{ backgroundColor: color + '33', border: `2px solid ${color}` }}
      >
        {avatar}
      </div>
      <div className="flex-1 min-w-0">
        <div className="flex items-baseline gap-2">
          <span className="font-medium text-slate-200">{displayName}</span>
          <span className="text-xs text-slate-500">
            {isUser ? '你' : msg.author_type}
            {isDecision && (
              <span className={`ml-1 ${decisionColor}`}>
                · {msg.decision_verdict}
              </span>
            )}
          </span>
          <span className="text-xs text-slate-600 ml-auto">
            {new Date(msg.created_at).toLocaleTimeString()}
          </span>
        </div>
        <div className="mt-1 text-slate-300 whitespace-pre-wrap text-sm">
          {msg.content}
        </div>
        {msg.mentions.length > 0 && (
          <div className="mt-1 text-xs text-slate-500">
            @ {msg.mentions.join(', ')}
          </div>
        )}
      </div>
    </div>
  );
}

function WorkItemCard({ wi }: { wi: WorkItem }) {
  return (
    <div className="card">
      <div className="flex items-center justify-between mb-1">
        <span className="text-xs text-slate-500">WI-{wi.sequence}</span>
        <span className="text-xs text-slate-400">{STATUS_LABELS[wi.status]}</span>
      </div>
      <div className="text-sm text-slate-200 font-medium">{wi.title}</div>
      <div className="text-xs text-slate-500 mt-1 line-clamp-2">{wi.description}</div>
      {wi.status === 'reviewing' && (
        <div className="mt-2 text-xs flex gap-2">
          <span className="text-green-400">✓{wi.approve_count}</span>
          <span className="text-yellow-400">✗{wi.reject_count}</span>
          <span className="text-red-400">⛔{wi.block_count}</span>
        </div>
      )}
    </div>
  );
}