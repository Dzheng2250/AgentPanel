import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle, Clock, Coins, Folder, Inbox, Plus, Square, Trash2, Wrench, X,
} from 'lucide-react';
import { useTaskStore } from '../stores/useTaskStore';
import { useAgentStore } from '../stores/useAgentStore';
import { useWebSocket } from '../hooks/useWebSocket';
import { confirm } from '../stores/useConfirmStore';
import { toast } from '../stores/useToastStore';
import type { Task } from '../types';
import { Button } from '../components/ui/Button';
import { Field } from '../components/ui/Field';
import { EmptyState } from '../components/ui/EmptyState';
import { TaskCardSkeleton } from '../components/ui/Skeleton';
import { StatusBadge, TASK_STATUS_HEX } from '../components/ui/StatusBadge';
import { RelTime } from '../components/ui/RelTime';

export function Dashboard() {
  useWebSocket();
  const { tasks, fetchAll, create, remove, abort, loading, error } = useTaskStore();
  const { groups, fetchGroups } = useAgentStore();

  const [showCreate, setShowCreate] = useState(false);
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [workspace, setWorkspace] = useState('');
  const [groupId, setGroupId] = useState('software-dev');
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => { fetchAll(); fetchGroups(); }, [fetchAll, fetchGroups]);

  const onCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title || !workspace) return;
    setSubmitting(true);
    try {
      await create({ title, description, workspace_path: workspace, group_id: groupId });
      setTitle(''); setDescription(''); setWorkspace('');
      setShowCreate(false);
      toast.success('任务已创建');
    } catch (e: any) {
      toast.error(`创建失败: ${e.message}`);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="p-6 max-w-5xl mx-auto">
      <div className="flex justify-between items-center mb-6">
        <div className="flex items-center gap-3">
          <h1 className="font-display text-xl font-semibold tracking-wide text-slate-100">Tasks</h1>
          {!loading && tasks.length > 0 && (
            <span className="badge bg-ink-800 border-line text-slate-400 font-mono">{tasks.length}</span>
          )}
        </div>
        <Button
          variant={showCreate ? 'ghost' : 'primary'}
          icon={showCreate ? <X size={15} /> : <Plus size={15} />}
          onClick={() => setShowCreate(!showCreate)}
        >
          {showCreate ? '取消' : '新建任务'}
        </Button>
      </div>

      {error && (
        <div className="flex items-start gap-2.5 card border-red-500/30 bg-red-500/[.06] mb-4 p-3 text-red-300 text-sm animate-fade-up">
          <AlertTriangle size={15} className="mt-0.5 flex-shrink-0" />
          <span className="min-w-0 break-all">{error}</span>
        </div>
      )}

      {showCreate && (
        <form onSubmit={onCreate} className="card p-4 mb-6 space-y-3 animate-slide-down shadow-lift">
          <Field label="标题">
            <input className="input" value={title} onChange={e => setTitle(e.target.value)} required autoFocus />
          </Field>
          <Field label="描述">
            <textarea className="input" rows={3} value={description} onChange={e => setDescription(e.target.value)} />
          </Field>
          <Field label="工作路径（绝对路径）">
            <input
              className="input font-mono text-[13px]"
              value={workspace}
              onChange={e => setWorkspace(e.target.value)}
              placeholder="D:\projects\my-repo"
              required
            />
          </Field>
          <Field label="组">
            <select className="input" value={groupId} onChange={e => setGroupId(e.target.value)}>
              {groups.map(g => (
                <option key={g.id} value={g.id}>{g.icon} {g.name}</option>
              ))}
            </select>
          </Field>
          <div className="flex gap-2 pt-1">
            <Button type="submit" variant="primary" loading={submitting}>
              {submitting ? '创建中' : '创建任务'}
            </Button>
            <Button type="button" variant="ghost" onClick={() => setShowCreate(false)}>取消</Button>
          </div>
        </form>
      )}

      {loading && tasks.length === 0 ? (
        <div className="grid gap-3">
          {[0, 1, 2].map(i => <TaskCardSkeleton key={i} />)}
        </div>
      ) : tasks.length === 0 ? (
        <EmptyState
          icon={<Inbox size={24} strokeWidth={1.5} />}
          title="还没有任务"
          description="创建第一个任务，开始多 Agent 协作"
          action={
            <Button variant="primary" icon={<Plus size={15} />} onClick={() => setShowCreate(true)}>
              新建任务
            </Button>
          }
        />
      ) : (
        <div className="grid gap-3">
          {tasks.map((t, i) => (
            <TaskCard key={t.id} task={t} index={i} onDelete={remove} onAbort={abort} />
          ))}
        </div>
      )}
    </div>
  );
}

function TaskCard({ task, index, onDelete, onAbort }: {
  task: Task;
  index: number;
  onDelete: (id: string) => Promise<void>;
  onAbort: (id: string) => Promise<void>;
}) {
  const group = useAgentStore(s => s.groups.find(g => g.id === task.group_id));

  const handleDelete = async (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    const ok = await confirm({
      title: '删除任务',
      message: `删除任务「${task.title}」？\n这将一并删除其下所有 work items 和消息，此操作不可恢复。`,
      danger: true,
      confirmLabel: '删除',
    });
    if (!ok) return;
    try {
      await onDelete(task.id);
    } catch (err: any) {
      toast.error(`删除失败: ${err.message}`);
    }
  };

  const handleAbort = async (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    const ok = await confirm({
      title: '终止任务',
      message: `终止任务「${task.title}」？进行中的工作会被停止。`,
      confirmLabel: '终止',
    });
    if (!ok) return;
    try {
      await onAbort(task.id);
    } catch (err: any) {
      toast.error(`终止失败: ${err.message}`);
    }
  };

  const statusColor = TASK_STATUS_HEX[task.status] ?? '#64748b';

  return (
    <div
      className="relative group animate-fade-up"
      style={{ animationDelay: `${Math.min(index, 8) * 45}ms` }}
    >
      <Link
        to={`/tasks/${task.id}`}
        className="card block pl-4 transition-all duration-200 hover:-translate-y-0.5 hover:border-line-strong hover:shadow-lift"
      >
        {/* 左侧状态色条 */}
        <span
          className="absolute left-0 top-3 bottom-3 w-[3px] rounded-full transition-all duration-200 group-hover:top-2.5 group-hover:bottom-2.5"
          style={{ background: statusColor }}
        />
        <div className="flex justify-between items-start gap-3 py-3.5 pr-3">
          <div className="min-w-0">
            <h3 className="text-slate-100 font-medium leading-snug">{task.title}</h3>
            <p className="text-slate-500 text-sm mt-1 line-clamp-2">{task.description}</p>
          </div>
          <StatusBadge status={task.status} kind="task" className="flex-shrink-0 mt-0.5" />
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 pb-3 pr-3 text-[11px] text-slate-500 transition-[padding] duration-150 group-hover:pr-[76px]">
          <span className="flex items-center gap-1.5 min-w-0 max-w-[300px]">
            <Folder size={12} className="flex-shrink-0" />
            <span className="font-mono truncate" title={task.workspace_path}>{task.workspace_path}</span>
          </span>
          <span className="flex items-center gap-1.5">
            <Wrench size={12} />
            {group?.icon} {group?.name || task.group_id}
          </span>
          <span className="flex items-center gap-1.5 font-mono">
            <Coins size={12} />
            ${task.total_cost_usd.toFixed(4)}
          </span>
          <span className="flex items-center gap-1.5">
            <Clock size={12} />
            <RelTime iso={task.created_at} />
          </span>
        </div>
      </Link>

      {/* hover 操作层（右下角；meta 行 hover 时让出空间，避免与状态徽章重叠） */}
      <div className="absolute bottom-3 right-3 flex gap-1.5 opacity-0 translate-y-1 group-hover:opacity-100 group-hover:translate-y-0 transition-all duration-150">
        {task.status !== 'aborted' && task.status !== 'done' && (
          <button
            onClick={handleAbort}
            className="w-7 h-7 rounded-md flex items-center justify-center bg-amber-500/10 border border-amber-500/30
              text-amber-300 hover:bg-amber-500/20 transition-colors"
            title="终止"
          >
            <Square size={12} fill="currentColor" />
          </button>
        )}
        <button
          onClick={handleDelete}
          className="w-7 h-7 rounded-md flex items-center justify-center bg-red-500/10 border border-red-500/30
            text-red-300 hover:bg-red-500/20 transition-colors"
          title="删除任务（不可恢复）"
        >
          <Trash2 size={13} />
        </button>
      </div>
    </div>
  );
}
