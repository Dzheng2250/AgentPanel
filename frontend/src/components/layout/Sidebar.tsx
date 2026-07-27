import { NavLink } from 'react-router-dom';
import { useEffect, useState, type ReactNode } from 'react';
import { ClipboardList, ScrollText, Users } from 'lucide-react';
import { api } from '../../lib/api';
import type { HealthInfo } from '../../types';
import { LogsModal } from '../logs/LogsModal';

function LogoMark() {
  return (
    <div className="w-8 h-8 rounded-lg bg-amber-500/10 border border-amber-500/25 shadow-glow-amber flex items-center justify-center flex-shrink-0">
      <svg
        width="16"
        height="16"
        viewBox="0 0 24 24"
        fill="none"
        stroke="#f59e0b"
        strokeWidth="1.7"
        strokeLinejoin="round"
      >
        <path d="M12 2l8.66 5v10L12 22l-8.66-5V7z" />
        <circle cx="12" cy="12" r="2.6" fill="#f59e0b" stroke="none" className="animate-pulse-soft" />
      </svg>
    </div>
  );
}

function NavItem({ to, icon, label }: { to: string; icon: ReactNode; label: string }) {
  return (
    <NavLink
      to={to}
      className={({ isActive }) =>
        `relative flex items-center gap-2.5 px-3 py-2 rounded-md text-sm transition-colors duration-150 ${
          isActive
            ? 'bg-amber-500/10 text-amber-300 font-medium'
            : 'text-slate-400 hover:text-slate-200 hover:bg-white/[.04]'
        }`
      }
    >
      {({ isActive }) => (
        <>
          {isActive && (
            <span className="absolute left-0 top-1/2 -translate-y-1/2 w-[3px] h-4 rounded-full bg-amber-400" />
          )}
          {icon}
          <span>{label}</span>
        </>
      )}
    </NavLink>
  );
}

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

  const ok = health?.status === 'ok';

  return (
    <aside className="w-56 bg-ink-900/80 backdrop-blur border-r border-line flex flex-col">
      {/* 品牌 */}
      <div className="h-14 px-4 flex items-center gap-2.5 border-b border-line flex-shrink-0">
        <LogoMark />
        <div className="min-w-0">
          <div className="font-display text-[13px] font-semibold tracking-[.18em] text-slate-100 leading-tight">
            AGENT PANEL
          </div>
          <div className="font-mono text-[10px] text-slate-500">v0.1.0 · local-first</div>
        </div>
      </div>

      {/* 导航 */}
      <nav className="flex-1 px-2 py-3 space-y-1">
        <NavItem to="/tasks" icon={<ClipboardList size={16} />} label="Tasks" />
        <NavItem to="/groups" icon={<Users size={16} />} label="Groups" />
        <button
          onClick={() => setShowLogs(true)}
          className="w-full flex items-center gap-2.5 px-3 py-2 rounded-md text-sm
            text-slate-400 hover:text-slate-200 hover:bg-white/[.04] transition-colors duration-150"
        >
          <ScrollText size={16} />
          <span className="flex-1 text-left">Logs</span>
          {recentErrors > 0 && (
            <span
              className="min-w-[18px] h-[18px] px-1 rounded-full bg-red-500/15 border border-red-500/30
                text-red-300 font-mono text-[10px] leading-[16px] text-center animate-pulse-soft"
            >
              {recentErrors}
            </span>
          )}
        </button>
      </nav>

      {/* 系统状态 */}
      <div className="p-3 flex-shrink-0">
        <div className="p-3 bg-ink-850 border border-line rounded-lg shadow-inset-hairline space-y-1.5">
          <div className="flex items-center gap-2">
            <span className="relative flex w-2 h-2">
              {ok && (
                <span className="absolute inline-flex h-full w-full rounded-full bg-emerald-400 animate-ping-dot" />
              )}
              <span
                className={`relative inline-flex h-2 w-2 rounded-full ${
                  ok ? 'bg-emerald-400' : 'bg-red-500 animate-pulse-soft'
                }`}
              />
            </span>
            <span className={`text-xs ${ok ? 'text-slate-300' : 'text-red-300'}`}>
              {health ? 'connected' : 'disconnected'}
            </span>
          </div>
          {health && (
            <>
              <div className="flex items-center justify-between text-[10px]">
                <span className="uppercase tracking-[.14em] text-slate-600">agents</span>
                <span className="font-mono text-slate-400">{health.active_agents}</span>
              </div>
              <div className="flex items-center justify-between text-[10px]">
                <span className="uppercase tracking-[.14em] text-slate-600">claude.exe</span>
                <span className="font-mono text-slate-400">{health.claude_exe_count}</span>
              </div>
              <div className="flex items-center justify-between text-[10px]">
                <span className="uppercase tracking-[.14em] text-slate-600">cost</span>
                <span className="font-mono text-amber-300/90">${health.total_cost_usd.toFixed(4)}</span>
              </div>
            </>
          )}
        </div>
      </div>

      {showLogs && <LogsModal onClose={() => setShowLogs(false)} />}
    </aside>
  );
}
