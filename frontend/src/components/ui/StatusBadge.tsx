// 状态徽标 —— task / work item / agent run 三种状态的单一映射源（收编原 STATUS_LABELS，去 emoji）

type Tone =
  | 'slate' | 'amber' | 'emerald' | 'red' | 'blue'
  | 'violet' | 'cyan' | 'sky' | 'orange';

export const STATUS_TONES: Record<Tone, { chip: string; dot: string }> = {
  slate:   { chip: 'bg-slate-500/10 text-slate-400 border-slate-500/25',       dot: 'bg-slate-400' },
  amber:   { chip: 'bg-amber-500/10 text-amber-300 border-amber-500/25',       dot: 'bg-amber-400' },
  emerald: { chip: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/25', dot: 'bg-emerald-400' },
  red:     { chip: 'bg-red-500/10 text-red-300 border-red-500/25',             dot: 'bg-red-400' },
  blue:    { chip: 'bg-blue-500/10 text-blue-300 border-blue-500/25',          dot: 'bg-blue-400' },
  violet:  { chip: 'bg-violet-500/10 text-violet-300 border-violet-500/25',    dot: 'bg-violet-400' },
  cyan:    { chip: 'bg-cyan-500/10 text-cyan-300 border-cyan-500/25',          dot: 'bg-cyan-400' },
  sky:     { chip: 'bg-sky-500/10 text-sky-300 border-sky-500/25',             dot: 'bg-sky-400' },
  orange:  { chip: 'bg-orange-500/10 text-orange-300 border-orange-500/25',    dot: 'bg-orange-400' },
};

interface StatusMeta {
  label: string;
  tone: Tone;
  pulse?: boolean;
}

export const TASK_STATUS_META: Record<string, StatusMeta> = {
  pending:     { label: '待开始', tone: 'slate' },
  in_progress: { label: '进行中', tone: 'amber', pulse: true },
  done:        { label: '已完成', tone: 'emerald' },
  aborted:     { label: '已终止', tone: 'red' },
};

// 任务卡左侧状态色条使用
export const TASK_STATUS_HEX: Record<string, string> = {
  pending: '#64748b',
  in_progress: '#f59e0b',
  done: '#10b981',
  aborted: '#ef4444',
};

export const WI_STATUS_META: Record<string, StatusMeta> = {
  pending:     { label: '待开始',   tone: 'slate' },
  aligning:    { label: '对齐中',   tone: 'blue', pulse: true },
  planned:     { label: '已规划',   tone: 'violet' },
  executing:   { label: '执行中',   tone: 'amber', pulse: true },
  reviewing:   { label: '评审中',   tone: 'cyan', pulse: true },
  summarizing: { label: '总结中',   tone: 'sky', pulse: true },
  done:        { label: '完成',     tone: 'emerald' },
  aborted:     { label: '终止',     tone: 'red' },
  replan:      { label: '重新规划', tone: 'orange', pulse: true },
};

export const RUN_STATE_META: Record<string, StatusMeta> = {
  pending:        { label: 'pending',        tone: 'slate' },
  queued:         { label: 'queued',         tone: 'slate' },
  running:        { label: 'running',        tone: 'blue', pulse: true },
  input_required: { label: 'input required', tone: 'amber', pulse: true },
  auth_required:  { label: 'auth required',  tone: 'amber', pulse: true },
  completed:      { label: 'completed',      tone: 'emerald' },
  failed:         { label: 'failed',         tone: 'red' },
  canceled:       { label: 'canceled',       tone: 'slate' },
};

const MAPS = { task: TASK_STATUS_META, wi: WI_STATUS_META, run: RUN_STATE_META };

export function StatusBadge({ status, kind = 'task', size = 'md', className = '' }: {
  status: string;
  kind?: 'task' | 'wi' | 'run';
  size?: 'sm' | 'md';
  className?: string;
}) {
  const meta: StatusMeta = MAPS[kind][status] ?? { label: status, tone: 'slate' };
  const t = STATUS_TONES[meta.tone];

  return (
    <span className={`badge ${t.chip} ${size === 'sm' ? 'px-1 py-0 text-[10px]' : ''} ${className}`}>
      <span className="relative flex w-1.5 h-1.5">
        {meta.pulse && (
          <span className={`absolute inline-flex h-full w-full rounded-full ${t.dot} animate-ping-dot`} />
        )}
        <span className={`relative inline-flex h-1.5 w-1.5 rounded-full ${t.dot}`} />
      </span>
      {meta.label}
    </span>
  );
}
