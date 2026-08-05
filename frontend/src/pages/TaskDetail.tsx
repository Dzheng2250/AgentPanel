import { useEffect, useState, useRef } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import {
  ArrowLeft, AtSign, Ban, Check, Clock, Coins, Info, MessageSquare,
  Send, Square, Trash2, X,
} from 'lucide-react';
import { useTaskStore } from '../stores/useTaskStore';
import { useAgentStore } from '../stores/useAgentStore';
import { useWebSocket } from '../hooks/useWebSocket';
import { api } from '../lib/api';
import { confirm } from '../stores/useConfirmStore';
import { toast } from '../stores/useToastStore';
import type { WorkItem, Message } from '../types';
import { ControlPlanePanel } from '../components/control-plane/ControlPlanePanel';
import { Button } from '../components/ui/Button';
import { SegmentedTabs } from '../components/ui/SegmentedTabs';
import { StatusBadge, STATUS_TONES, WI_STATUS_META } from '../components/ui/StatusBadge';
import { RelTime } from '../components/ui/RelTime';
import { PageHeaderSkeleton, ListSkeleton } from '../components/ui/Skeleton';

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

const VERDICT_STYLE: Record<string, string> = {
  approve: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/25',
  request_changes: 'bg-amber-500/10 text-amber-300 border-amber-500/25',
  block: 'bg-red-500/10 text-red-300 border-red-500/25',
  comment: 'bg-slate-500/10 text-slate-400 border-slate-500/25',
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
      await fetchOne(taskId);
      setContent(''); setMentions([]);
    } catch (e: any) {
      toast.error(`发送失败: ${e.message}`);
    }
  };

  const onAbort = async () => {
    if (!taskId) return;
    const ok = await confirm({
      title: '终止任务',
      message: `终止任务「${current?.task.title}」？进行中的工作会被停止。`,
      confirmLabel: '终止',
    });
    if (!ok) return;
    try {
      await abort(taskId);
    } catch (e: any) {
      toast.error(`终止失败: ${e.message}`);
    }
  };

  const onDelete = async () => {
    if (!taskId) return;
    const ok = await confirm({
      title: '删除任务',
      message: `删除任务「${current?.task.title}」？\n这将一并删除其下所有 work items 和消息。\n此操作不可恢复。`,
      danger: true,
      confirmLabel: '删除',
    });
    if (!ok) return;
    try {
      await remove(taskId);
      navigate('/tasks');
    } catch (e: any) {
      toast.error(`删除失败: ${e.message}`);
    }
  };

  if (!current) {
    return (
      <div className="flex h-full">
        <div className="flex-1 border-r border-line">
          <PageHeaderSkeleton />
          <div className="p-6"><ListSkeleton rows={4} /></div>
        </div>
        <div className="w-80 p-4"><ListSkeleton rows={5} /></div>
      </div>
    );
  }

  const profileById = (id: string) => profiles.find(p => p.id === id);
  const colorFor = (id: string) =>
    profileById(id)?.color || ROLE_COLORS[id] || '#64748b';
  const avatarFor = (id: string) =>
    profileById(id)?.avatar_emoji || (id === 'user' ? '🧑' : '🤖');
  const mentionOf = (id: string) => ({
    name: profileById(id)?.display_name || id,
    color: colorFor(id),
  });

  // 当前任务所属组 + 组内成员
  const currentGroup = groups.find(g => g.id === current.task.group_id);
  const groupMemberIds = new Set(currentGroup?.members.map(m => m.agent_profile_id) || []);
  const mentionableProfiles = currentGroup
    ? profiles.filter(p => p.id !== 'user' && groupMemberIds.has(p.id))
    : profiles.filter(p => p.id !== 'user');

  const sortedWis = [...current.work_items].sort((a, b) => a.sequence - b.sequence);

  return (
    <div className="flex h-full">
      {/* 左栏：任务头 + 时间线 + composer */}
      <div className="flex-1 flex flex-col min-w-0 border-r border-line">
        <div className="px-6 py-4 border-b border-line bg-ink-900/40 backdrop-blur flex-shrink-0">
          <button
            onClick={() => navigate('/tasks')}
            className="flex items-center gap-1 text-xs text-slate-500 hover:text-slate-300 transition-colors mb-2"
          >
            <ArrowLeft size={13} />
            返回任务列表
          </button>
          <div className="flex items-start justify-between gap-3">
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2.5 flex-wrap">
                <h1 className="font-display text-lg font-semibold text-slate-100 leading-tight">
                  {current.task.title}
                </h1>
                <StatusBadge status={current.task.status} kind="task" />
                {currentGroup && (
                  <span
                    className="badge bg-ink-800 border-line text-slate-400"
                    title={`当前任务的协作组：${currentGroup.name}`}
                  >
                    {currentGroup.icon} {currentGroup.name}
                  </span>
                )}
              </div>
              {current.task.description && (
                <p className="text-slate-500 text-sm mt-1">{current.task.description}</p>
              )}
              <div className="mt-1.5 flex items-center gap-4 text-[11px] text-slate-500">
                <span className="flex items-center gap-1.5 font-mono">
                  <Coins size={11} />
                  ${current.task.total_cost_usd.toFixed(4)}
                </span>
                <span className="flex items-center gap-1.5">
                  <Clock size={11} />
                  <RelTime iso={current.task.created_at} />
                </span>
              </div>
            </div>
            <div className="flex gap-1.5 flex-shrink-0">
              {current.task.status !== 'aborted' && current.task.status !== 'done' && (
                <button
                  onClick={onAbort}
                  className="w-8 h-8 rounded-md flex items-center justify-center bg-amber-500/10 border
                    border-amber-500/30 text-amber-300 hover:bg-amber-500/20 transition-colors"
                  title="终止任务"
                >
                  <Square size={13} fill="currentColor" />
                </button>
              )}
              <button
                onClick={onDelete}
                className="w-8 h-8 rounded-md flex items-center justify-center bg-red-500/10 border
                  border-red-500/30 text-red-300 hover:bg-red-500/20 transition-colors"
                title="删除任务（不可恢复）"
              >
                <Trash2 size={14} />
              </button>
            </div>
          </div>
        </div>

        <div className="flex-1 overflow-auto p-6 space-y-4">
          {current.messages.length === 0 ? (
            <div className="flex flex-col items-center py-16 text-slate-600 animate-fade-in">
              <MessageSquare size={22} strokeWidth={1.5} />
              <div className="mt-3 text-sm">还没有消息</div>
            </div>
          ) : (
            current.messages.map(m => (
              <MessageBubble
                key={m.id}
                msg={m}
                color={colorFor(m.author_id)}
                avatar={avatarFor(m.author_id)}
                displayName={profileById(m.author_id)?.display_name || m.author_id}
                mentionOf={mentionOf}
              />
            ))
          )}
          <div ref={messagesEndRef} />
        </div>

        {/* Composer */}
        <div className="border-t border-line bg-ink-900/70 backdrop-blur p-4 flex-shrink-0">
          {showMentions && (
            <div className="mb-2.5 flex flex-wrap items-center gap-1.5 animate-slide-down">
              {mentionableProfiles.filter(p => !mentions.includes(p.id)).map(p => (
                <button
                  key={p.id}
                  className="badge transition-transform duration-100 hover:scale-105"
                  style={{
                    backgroundColor: (p.color || '#64748b') + '1f',
                    color: p.color || '#94a3b8',
                    borderColor: (p.color || '#64748b') + '4d',
                  }}
                  onClick={() => {
                    setMentions([...mentions, p.id]);
                    setShowMentions(false);
                  }}
                >
                  {p.avatar_emoji} {p.display_name}
                </button>
              ))}
              {currentGroup && (
                <span className="ml-1 text-xs text-slate-500 self-center">
                  （仅 {currentGroup.icon} {currentGroup.name} 的成员）
                </span>
              )}
            </div>
          )}
          <div className="flex gap-2 items-center">
            <button
              className={`btn btn-ghost px-2.5 ${showMentions ? 'text-amber-300 bg-amber-500/10' : ''}`}
              onClick={() => setShowMentions(!showMentions)}
              title="@ mention"
            >
              <AtSign size={16} />
            </button>
            <input
              className="input flex-1"
              value={content}
              onChange={e => setContent(e.target.value)}
              onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }}}
              placeholder="发消息给协作组…"
            />
            <Button variant="primary" icon={<Send size={14} />} onClick={send}>发送</Button>
          </div>
          <div className="mt-2 flex items-center justify-between gap-3">
            <div className="flex flex-wrap gap-1 min-h-[22px]">
              {mentions.map(id => {
                const m = mentionOf(id);
                return (
                  <span
                    key={id}
                    className="badge"
                    style={{
                      backgroundColor: m.color + '1f',
                      color: m.color,
                      borderColor: m.color + '4d',
                    }}
                  >
                    @{m.name}
                    <button
                      className="ml-0.5 opacity-60 hover:opacity-100"
                      onClick={() => setMentions(mentions.filter(x => x !== id))}
                      title="移除"
                    >
                      <X size={11} />
                    </button>
                  </span>
                );
              })}
            </div>
            <div className="text-[11px] text-slate-600 flex-shrink-0 hidden sm:block">
              <span className="kbd">Enter</span> 发送 · <span className="kbd">Shift+Enter</span> 换行
            </div>
          </div>
        </div>
      </div>

      {/* 右栏：Work Items / Control Plane */}
      <div className="w-80 flex flex-col flex-shrink-0 bg-ink-900/30">
        <div className="p-3 flex-shrink-0">
          <SegmentedTabs
            value={rightTab}
            onChange={setRightTab}
            options={[
              {
                value: 'work-items',
                label: <>Work Items <span className="font-mono opacity-60">{sortedWis.length}</span></>,
              },
              { value: 'control-plane', label: 'Control Plane' },
            ]}
          />
        </div>
        <div className="flex-1 overflow-auto px-3 pb-3">
          {rightTab === 'work-items' ? (
            <WorkItemPipeline items={sortedWis} />
          ) : (
            taskId && <ControlPlanePanel taskId={taskId} />
          )}
        </div>
      </div>
    </div>
  );
}

function MessageBubble({ msg, color, avatar, displayName, mentionOf }: {
  msg: Message;
  color: string;
  avatar: string;
  displayName: string;
  mentionOf: (id: string) => { name: string; color: string };
}) {
  const isUser = msg.author_type === 'user';
  const isSystem = msg.author_type === 'system';
  const isDecision = msg.type === 'decision';

  if (isSystem) {
    return (
      <div className="flex items-center justify-center gap-2 py-0.5 animate-fade-up">
        <Info size={12} className="text-slate-600 flex-shrink-0" />
        <span className="text-xs text-slate-600 text-center">{msg.content}</span>
      </div>
    );
  }

  const verdictIcon =
    msg.decision_verdict === 'approve' ? <Check size={11} />
    : msg.decision_verdict === 'block' ? <Ban size={11} />
    : msg.decision_verdict === 'request_changes' ? <X size={11} />
    : <MessageSquare size={11} />;

  return (
    <div className="flex gap-3 animate-fade-up">
      <div
        className="w-9 h-9 rounded-lg flex items-center justify-center text-lg flex-shrink-0"
        style={{
          backgroundColor: color + '26',
          border: `1.5px solid ${color}66`,
          boxShadow: `0 0 14px -6px ${color}`,
        }}
      >
        {avatar}
      </div>
      <div
        className={`flex-1 min-w-0 ${
          msg.interrupt ? 'border-l-2 border-amber-500/60 pl-3 -ml-1' : ''
        }`}
      >
        <div className="flex items-center gap-2 flex-wrap">
          <span className="font-medium" style={{ color }}>{displayName}</span>
          <span className="text-xs text-slate-600">{isUser ? '你' : msg.author_type}</span>
          {isDecision && msg.decision_verdict && (
            <span className={`badge ${VERDICT_STYLE[msg.decision_verdict] ?? VERDICT_STYLE.comment}`}>
              {verdictIcon}
              {msg.decision_verdict}
            </span>
          )}
          {msg.interrupt && (
            <span className="badge bg-amber-500/10 text-amber-300 border-amber-500/25">打断</span>
          )}
          <span className="font-mono text-[11px] text-slate-600 ml-auto flex-shrink-0">
            {new Date(msg.created_at).toLocaleTimeString()}
          </span>
        </div>
        <div className="mt-1 text-slate-300 whitespace-pre-wrap text-sm leading-relaxed break-words">
          {msg.content}
        </div>
        {msg.mentions.length > 0 && (
          <div className="mt-1.5 flex flex-wrap gap-1">
            {msg.mentions.map(id => {
              const m = mentionOf(id);
              return (
                <span
                  key={id}
                  className="badge"
                  style={{
                    backgroundColor: m.color + '1a',
                    color: m.color,
                    borderColor: m.color + '40',
                  }}
                >
                  @{m.name}
                </span>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

const WI_ACTIVE_STATUSES = new Set(['aligning', 'planned', 'executing', 'reviewing', 'summarizing', 'replan']);

function WorkItemPipeline({ items }: { items: WorkItem[] }) {
  if (items.length === 0) {
    return (
      <div className="text-slate-600 text-sm text-center py-8 animate-fade-in">
        暂无 Work Items
      </div>
    );
  }

  return (
    <div>
      {items.map((wi, i) => (
        <WorkItemNode key={wi.id} wi={wi} index={i} isLast={i === items.length - 1} />
      ))}
    </div>
  );
}

function WorkItemNode({ wi, index, isLast }: { wi: WorkItem; index: number; isLast: boolean }) {
  const profiles = useAgentStore(s => s.profiles);
  const meta = WI_STATUS_META[wi.status] ?? { label: wi.status, tone: 'slate' as const };
  const tone = STATUS_TONES[meta.tone];
  const writer = wi.current_writer_profile_id
    ? profiles.find(p => p.id === wi.current_writer_profile_id)
    : undefined;

  return (
    <div
      className="flex gap-3 animate-fade-up"
      style={{ animationDelay: `${Math.min(index, 8) * 40}ms` }}
    >
      {/* 轨道 + 状态节点 */}
      <div className="flex flex-col items-center pt-3.5 flex-shrink-0">
        <span className="relative flex w-3 h-3">
          {meta.pulse && (
            <span className={`absolute inline-flex h-full w-full rounded-full ${tone.dot} animate-ping-dot`} />
          )}
          <span className={`relative inline-flex h-3 w-3 rounded-full border-2 border-ink-900 ${tone.dot}`} />
        </span>
        {!isLast && <span className="w-px flex-1 bg-ink-600 mt-1.5" />}
      </div>

      {/* 卡片 */}
      <div
        className={`flex-1 min-w-0 rounded-md border border-line bg-ink-850 p-2.5 shadow-inset-hairline
          transition-colors duration-150 hover:border-line-strong ${isLast ? '' : 'mb-2.5'}`}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="font-mono text-[11px] text-slate-500">WI-{wi.sequence}</span>
          <StatusBadge status={wi.status} kind="wi" size="sm" />
        </div>
        <div className="mt-1 text-sm text-slate-200 font-medium leading-snug">{wi.title}</div>
        <div className="mt-0.5 text-xs text-slate-500 line-clamp-2">{wi.description}</div>

        {writer && WI_ACTIVE_STATUSES.has(wi.status) && (
          <div className="mt-2 flex items-center gap-1.5 text-xs">
            <span>{writer.avatar_emoji}</span>
            <span style={{ color: writer.color || '#94a3b8' }}>{writer.display_name}</span>
            <span className="text-slate-600">处理中</span>
          </div>
        )}

        {wi.status === 'reviewing' && (
          <div className="mt-2 flex gap-1.5">
            <span className="badge bg-emerald-500/10 text-emerald-300 border-emerald-500/25">
              <Check size={10} /> {wi.approve_count}
            </span>
            <span className="badge bg-amber-500/10 text-amber-300 border-amber-500/25">
              <X size={10} /> {wi.reject_count}
            </span>
            <span className="badge bg-red-500/10 text-red-300 border-red-500/25">
              <Ban size={10} /> {wi.block_count}
            </span>
          </div>
        )}
      </div>
    </div>
  );
}
