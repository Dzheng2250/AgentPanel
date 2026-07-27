import type { ReactNode } from 'react';
import { AlertTriangle, CheckCircle2, Info, X } from 'lucide-react';
import { useToastStore, type ToastKind } from '../../stores/useToastStore';

const KIND_STYLE: Record<ToastKind, { wrap: string; icon: ReactNode }> = {
  success: {
    wrap: 'bg-emerald-950/90 border-emerald-500/30 text-emerald-100',
    icon: <CheckCircle2 size={15} className="text-emerald-400 flex-shrink-0" />,
  },
  error: {
    wrap: 'bg-red-950/90 border-red-500/30 text-red-100',
    icon: <AlertTriangle size={15} className="text-red-400 flex-shrink-0" />,
  },
  info: {
    wrap: 'bg-ink-800/95 border-line-strong text-slate-200',
    icon: <Info size={15} className="text-amber-300 flex-shrink-0" />,
  },
};

export function ToastHost() {
  const toasts = useToastStore(s => s.toasts);
  const dismiss = useToastStore(s => s.dismiss);

  return (
    <div className="fixed bottom-4 right-4 z-[70] flex flex-col items-end gap-2" aria-live="polite">
      {toasts.map(t => {
        const k = KIND_STYLE[t.kind];
        return (
          <div
            key={t.id}
            className={`animate-toast-in group flex items-center gap-2.5 py-2.5 pl-3 pr-2
              rounded-lg border shadow-lift text-sm backdrop-blur ${k.wrap}`}
          >
            {k.icon}
            <span className="max-w-xs leading-snug">{t.message}</span>
            <button
              onClick={() => dismiss(t.id)}
              className="opacity-40 group-hover:opacity-100 transition-opacity p-1 rounded hover:bg-white/10"
              title="关闭"
            >
              <X size={13} />
            </button>
          </div>
        );
      })}
    </div>
  );
}
