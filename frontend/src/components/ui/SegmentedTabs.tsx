import type { ReactNode } from 'react';

export function SegmentedTabs<T extends string>({ options, value, onChange, className = '' }: {
  options: Array<{ value: T; label: ReactNode }>;
  value: T;
  onChange: (value: T) => void;
  className?: string;
}) {
  return (
    <div className={`flex rounded-lg bg-ink-800 border border-line p-1 ${className}`}>
      {options.map(o => (
        <button
          key={o.value}
          onClick={() => onChange(o.value)}
          className={`flex-1 flex items-center justify-center gap-1.5 rounded-md px-2 py-1.5
            text-xs font-medium transition-all duration-150 ${
              value === o.value
                ? 'bg-ink-600 text-slate-100 shadow-sm'
                : 'text-slate-400 hover:text-slate-200'
            }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
