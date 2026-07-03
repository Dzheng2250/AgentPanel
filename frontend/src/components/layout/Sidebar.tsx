import { NavLink } from 'react-router-dom';
import { useEffect, useState } from 'react';
import { api } from '../../lib/api';
import type { HealthInfo } from '../../types';
import { LogsModal } from '../logs/LogsModal';

export function Sidebar() {
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [showLogs, setShowLogs] = useState(false);
  const [recentErrors, setRecentErrors] = useState(0);

  useEffect(() => {
    const fetch = () => api.health().then(setHealth).catch(() => setHealth(null));
    fetch();
    const t = setInterval(fetch, 5000);
    return () => clearInterval(t);
  }, []);

  // Poll WARNING/ERROR log counts every 10s
  useEffect(() => {
    let alive = true;
    const fetch = async () => {
      try {
        const r = await api.getLogs(100, 'ERROR');
        if (alive) setRecentErrors(r.count);
      } catch { /* ignore */ }
    };
    fetch();
    const t = setInterval(fetch, 10000);
    return () => { alive = false; clearInterval(t); };
  }, []);

  return (
    <aside className="w-56 bg-slate-950 border-r border-slate-800 flex flex-col">
      <div className="px-4 py-4 border-b border-slate-800">
        <div className="text-lg font-bold text-slate-100">🎯 Agent Panel</div>
        <div className="text-xs text-slate-500 mt-1">v0.1.0</div>
      </div>

      <nav className="flex-1 px-2 py-3 space-y-1">
        <NavLink to="/tasks" className={({ isActive }) =>
          `flex items-center px-3 py-2 rounded text-sm ${
            isActive ? 'bg-slate-800 text-white' : 'text-slate-300 hover:bg-slate-800'
          }`}>
          📋 Tasks
        </NavLink>
        <NavLink to="/groups" className={({ isActive }) =>
          `flex items-center px-3 py-2 rounded text-sm ${
            isActive ? 'bg-slate-800 text-white' : 'text-slate-300 hover:bg-slate-800'
          }`}>
          🛠️ Groups
        </NavLink>
        <button
          onClick={() => setShowLogs(true)}
          className="w-full flex items-center justify-between px-3 py-2 rounded text-sm text-slate-300 hover:bg-slate-800"
        >
          <span>📜 Logs</span>
          {recentErrors > 0 && (
            <span className="bg-red-900 text-red-300 text-xs px-1.5 rounded-full">
              {recentErrors}
            </span>
          )}
        </button>
      </nav>

      <div className="px-3 py-3 border-t border-slate-800 text-xs space-y-1">
        <div className="flex items-center gap-2">
          <span className={`w-2 h-2 rounded-full ${
            health?.status === 'ok' ? 'bg-green-500' : 'bg-red-500'
          }`} />
          <span className="text-slate-400">
            {health ? 'connected' : 'disconnected'}
          </span>
        </div>
        {health && (
          <>
            <div className="text-slate-500">claude.exe: {health.claude_exe_count}</div>
            <div className="text-slate-500">cost: ${health.total_cost_usd.toFixed(4)}</div>
          </>
        )}
      </div>

      {showLogs && <LogsModal onClose={() => setShowLogs(false)} />}
    </aside>
  );
}