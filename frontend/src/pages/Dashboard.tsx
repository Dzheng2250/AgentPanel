import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useTaskStore } from '../stores/useTaskStore';
import { useAgentStore } from '../stores/useAgentStore';
import { useWebSocket } from '../hooks/useWebSocket';
import type { Task } from '../types';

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
      const t = await create({ title, description, workspace_path: workspace, group_id: groupId });
      setTitle(''); setDescription(''); setWorkspace('');
      setShowCreate(false);
    } catch (e: any) {
      alert(`创建失败: ${e.message}`);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="p-6 max-w-5xl mx-auto">
      <div className="flex justify-between items-center mb-6">
        <h1 className="text-2xl font-bold text-slate-100">📋 Tasks</h1>
        <button
          className="btn btn-primary"
          onClick={() => setShowCreate(!showCreate)}
        >
          {showCreate ? '取消' : '+ 新建任务'}
        </button>
      </div>

      {error && (
        <div className="card border-red-800 bg-red-950/30 mb-4 text-red-300 text-sm">
          {error}
        </div>
      )}

      {showCreate && (
        <form onSubmit={onCreate} className="card mb-6 space-y-3">
          <div>
            <label className="text-sm text-slate-400">标题</label>
            <input className="input mt-1" value={title} onChange={e => setTitle(e.target.value)} required />
          </div>
          <div>
            <label className="text-sm text-slate-400">描述</label>
            <textarea className="input mt-1" rows={3} value={description} onChange={e => setDescription(e.target.value)} />
          </div>
          <div>
            <label className="text-sm text-slate-400">工作路径（绝对路径）</label>
            <input className="input mt-1" value={workspace} onChange={e => setWorkspace(e.target.value)} required />
          </div>
          <div>
            <label className="text-sm text-slate-400">组</label>
            <select className="input mt-1" value={groupId} onChange={e => setGroupId(e.target.value)}>
              {groups.map(g => (
                <option key={g.id} value={g.id}>{g.icon} {g.name}</option>
              ))}
            </select>
          </div>
          <button type="submit" className="btn btn-primary" disabled={submitting}>
            {submitting ? '创建中...' : '创建'}
          </button>
        </form>
      )}

      {loading && tasks.length === 0 ? (
        <div className="text-slate-500 text-center py-12">加载中...</div>
      ) : tasks.length === 0 ? (
        <div className="card text-center py-12">
          <div className="text-4xl mb-4">📋</div>
          <div className="text-slate-400">还没有任务</div>
          <div className="text-slate-500 text-sm mt-2">点 "+ 新建任务" 开始</div>
        </div>
      ) : (
        <div className="grid gap-3">
          {tasks.map(t => <TaskCard key={t.id} task={t} onDelete={remove} onAbort={abort} />)}
        </div>
      )}
    </div>
  );
}

function TaskCard({ task, onDelete, onAbort }: {
  task: Task;
  onDelete: (id: string) => Promise<void>;
  onAbort: (id: string) => Promise<void>;
}) {
  const group = useAgentStore(s => s.groups.find(g => g.id === task.group_id));
  const navigate = useNavigate();

  const handleDelete = (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (!confirm(`删除任务 "${task.title}"?\n这将一并删除其下所有 work items 和消息。`)) return;
    onDelete(task.id).catch(err => alert(`删除失败: ${err.message}`));
  };

  const handleAbort = (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (!confirm(`终止任务 "${task.title}"?`)) return;
    onAbort(task.id).catch(err => alert(`终止失败: ${err.message}`));
  };

  return (
    <div className="relative group">
      <Link to={`/tasks/${task.id}`} className="card hover:border-slate-700 transition-colors block">
        <div className="flex justify-between items-start">
          <div>
            <h3 className="text-slate-100 font-medium">{task.title}</h3>
            <p className="text-slate-500 text-sm mt-1 line-clamp-2">{task.description}</p>
          </div>
          <span className={`badge ${
            task.status === 'done' ? 'bg-green-900 text-green-300' :
            task.status === 'in_progress' ? 'bg-blue-900 text-blue-300' :
            task.status === 'aborted' ? 'bg-red-900 text-red-300' :
            'bg-slate-800 text-slate-400'
          }`}>
            {task.status}
          </span>
        </div>
        <div className="mt-3 flex gap-4 text-xs text-slate-500">
          <span>📁 {task.workspace_path}</span>
          <span>🛠️ {group?.icon} {group?.name || task.group_id}</span>
          <span>💰 ${task.total_cost_usd.toFixed(4)}</span>
          <span>🕐 {new Date(task.created_at).toLocaleString()}</span>
        </div>
      </Link>
      <div className="absolute top-2 right-2 flex gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
        {task.status !== 'aborted' && task.status !== 'done' && (
          <button
            onClick={handleAbort}
            className="text-xs px-2 py-1 bg-yellow-900/80 hover:bg-yellow-800 text-yellow-100 rounded"
            title="终止"
          >
            ⏸ 终止
          </button>
        )}
        <button
          onClick={handleDelete}
          className="text-xs px-2 py-1 bg-red-900/80 hover:bg-red-800 text-red-100 rounded"
          title="删除任务（不可恢复）"
        >
          🗑 删除
        </button>
      </div>
    </div>
  );
}
