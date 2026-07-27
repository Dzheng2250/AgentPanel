import type { ReactNode } from 'react';

export function EmptyState({ icon, title, description, action }: {
  icon: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center py-16 animate-fade-up">
      <div className="w-14 h-14 rounded-xl border border-line bg-ink-850 shadow-glow-amber flex items-center justify-center text-slate-500">
        {icon}
      </div>
      <div className="mt-4 text-slate-300 font-medium">{title}</div>
      {description && <div className="mt-1 text-sm text-slate-500">{description}</div>}
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}
