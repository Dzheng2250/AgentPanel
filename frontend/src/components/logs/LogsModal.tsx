import { useEffect, useState } from 'react';
import { RotateCw, ScrollText, X } from 'lucide-react';
import { api } from '../../lib/api';
import { Modal } from '../ui/Modal';

interface Props {
  onClose: () => void;
}

interface LogEntry {
  ts: string;
  level: string;
  msg: string;
  logger?: string;
  [k: string]: any;
}

const LEVEL_STYLE: Record<string, string> = {
  DEBUG: 'bg-slate-500/10 text-slate-500 border-slate-500/20',
  INFO: 'bg-blue-500/10 text-blue-300 border-blue-500/20',
  WARNING: 'bg-amber-500/10 text-amber-300 border-amber-500/20',
  ERROR: 'bg-red-500/10 text-red-300 border-red-500/20',
  CRITICAL: 'bg-red-500/15 text-red-200 border-red-500/30 font-bold',
};

export function LogsModal({ onClose }: Props) {
  const [entries, setEntries] = useState<LogEntry[]>([]);
  const [filter, setFilter] = useState<string>('');
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = async () => {
    setRefreshing(true);
    try {
      const response = await api.getLogs(500);
      setEntries([...response.entries].reverse());
      setLoadError(null);
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : String(error));
    } finally {
      setRefreshing(false);
    }
  };

  useEffect(() => { load(); }, []);

  useEffect(() => {
    if (!autoRefresh) return;
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [autoRefresh]);

  const filtered = filter
    ? entries.filter(e =>
        (e.level || '').toUpperCase() === filter.toUpperCase() ||
        (e.msg || '').toLowerCase().includes(filter.toLowerCase())
      )
    : entries;

  return (
    <Modal onClose={onClose} maxWidthClass="max-w-5xl">
      {/* Header */}
      <div className="flex items-center gap-3 p-4 border-b border-line flex-shrink-0 flex-wrap">
        <ScrollText size={18} className="text-amber-300 flex-shrink-0" />
        <h2 className="font-display text-base font-semibold text-slate-100">System Logs</h2>
        <span className="font-mono text-[10px] text-slate-500">
          {entries.length} entries (last 500)
        </span>
        <div className="ml-auto flex items-center gap-2">
          <select className="input w-auto text-xs py-1" value={filter} onChange={e => setFilter(e.target.value)}>
            <option value="">All levels</option>
            <option value="DEBUG">DEBUG</option>
            <option value="INFO">INFO</option>
            <option value="WARNING">WARNING</option>
            <option value="ERROR">ERROR</option>
          </select>
          <label className="text-xs text-slate-400 flex items-center gap-1.5 cursor-pointer select-none">
            <input
              type="checkbox"
              className="accent-amber-500"
              checked={autoRefresh}
              onChange={e => setAutoRefresh(e.target.checked)}
            />
            auto
          </label>
          <button
            className="btn btn-ghost px-2"
            onClick={load}
            title="刷新"
            disabled={refreshing}
          >
            <RotateCw size={14} className={refreshing ? 'animate-spin' : ''} />
          </button>
          <button className="btn btn-ghost px-2" onClick={onClose} title="关闭 (Esc)">
            <X size={16} />
          </button>
        </div>
      </div>

      {loadError && (
        <div className="border-b border-red-500/30 bg-red-500/[.06] px-4 py-2 text-xs text-red-300 flex-shrink-0">
          日志加载失败：{loadError}
        </div>
      )}

      {/* 表头 */}
      <div className="flex gap-2 px-4 py-1.5 border-b border-line text-[10px] uppercase tracking-wider text-slate-600 flex-shrink-0">
        <span className="w-20 flex-shrink-0">时间</span>
        <span className="w-20 flex-shrink-0">级别</span>
        <span className="w-40 flex-shrink-0">Logger</span>
        <span className="flex-1">消息</span>
      </div>

      {/* Body */}
      <div className="flex-1 overflow-auto p-2 font-mono text-xs">
        {filtered.length === 0 ? (
          <div className="text-slate-600 text-center py-12">暂无日志</div>
        ) : (
          filtered.map((e, i) => (
            <div key={i} className="flex items-start gap-2 px-2 py-1 rounded hover:bg-white/[.03] transition-colors">
              <span className="text-slate-600 w-20 flex-shrink-0 leading-5">
                {e.ts ? e.ts.slice(11, 19) : '        '}
              </span>
              <span className="w-20 flex-shrink-0">
                <span className={`badge ${LEVEL_STYLE[e.level] || 'bg-slate-500/10 text-slate-400 border-slate-500/20'}`}>
                  {e.level || '?'}
                </span>
              </span>
              <span className="text-slate-500 w-40 flex-shrink-0 truncate leading-5" title={e.logger}>
                {e.logger?.split('.').pop() || '?'}
              </span>
              <span className="text-slate-300 flex-1 break-all leading-5">{e.msg}</span>
            </div>
          ))
        )}
      </div>
    </Modal>
  );
}
