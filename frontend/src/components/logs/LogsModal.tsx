import { useEffect, useState } from 'react';
import { api } from '../../lib/api';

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

const LEVEL_COLORS: Record<string, string> = {
  DEBUG: 'text-slate-500',
  INFO: 'text-blue-300',
  WARNING: 'text-yellow-300',
  ERROR: 'text-red-400',
  CRITICAL: 'text-red-500 font-bold',
};

export function LogsModal({ onClose }: Props) {
  const [entries, setEntries] = useState<LogEntry[]>([]);
  const [filter, setFilter] = useState<string>('');
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const load = async () => {
    try {
      const response = await api.getLogs(500);
      setEntries([...response.entries].reverse());
      setLoadError(null);
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : String(error));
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
    <div className="fixed inset-0 bg-black/60 z-50 flex items-center justify-center p-4"
         onClick={onClose}>
      <div className="bg-slate-900 border border-slate-700 rounded-lg w-full max-w-5xl max-h-[90vh] flex flex-col"
           onClick={e => e.stopPropagation()}>

        {/* Header */}
        <div className="flex items-center gap-3 p-4 border-b border-slate-800">
          <h2 className="text-lg font-bold text-slate-100">📜 System Logs</h2>
          <span className="text-xs text-slate-500">
            {entries.length} entries (last 500)
          </span>
          <div className="ml-auto flex items-center gap-2">
            <select className="input text-xs py-1" value={filter} onChange={e => setFilter(e.target.value)}>
              <option value="">All levels</option>
              <option value="DEBUG">DEBUG</option>
              <option value="INFO">INFO</option>
              <option value="WARNING">WARNING</option>
              <option value="ERROR">ERROR</option>
            </select>
            <label className="text-xs text-slate-400 flex items-center gap-1">
              <input type="checkbox" checked={autoRefresh} onChange={e => setAutoRefresh(e.target.checked)} />
              auto
            </label>
            <button className="btn btn-secondary text-xs py-1" onClick={load}>↻</button>
            <button className="text-slate-400 hover:text-slate-100 text-xl" onClick={onClose}>×</button>
          </div>
        </div>

        {/* Body */}
        {loadError && (
          <div className="border-b border-red-900 bg-red-950/60 px-4 py-2 text-xs text-red-300">
            日志加载失败：{loadError}
          </div>
        )}
        <div className="flex-1 overflow-auto p-2 font-mono text-xs">
          {filtered.length === 0 ? (
            <div className="text-slate-500 text-center py-12">暂无日志</div>
          ) : (
            filtered.map((e, i) => (
              <div key={i} className="flex gap-2 px-2 py-0.5 hover:bg-slate-800/50">
                <span className="text-slate-600 w-32 flex-shrink-0">
                  {e.ts ? e.ts.slice(11, 19) : '         '}
                </span>
                <span className={`w-16 flex-shrink-0 ${LEVEL_COLORS[e.level] || 'text-slate-400'}`}>
                  [{e.level || '?'}]
                </span>
                <span className="text-slate-500 w-40 flex-shrink-0 truncate" title={e.logger}>
                  {e.logger?.split('.').pop() || '?'}
                </span>
                <span className="text-slate-200 flex-1 break-all">
                  {e.msg}
                </span>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}