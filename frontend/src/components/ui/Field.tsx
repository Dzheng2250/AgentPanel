import type { ReactNode } from 'react';

// 表单字段包装：统一 label 样式

export function Field({ label, children, className = '' }: {
  label: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={className}>
      <label className="block text-xs text-slate-400 mb-1">{label}</label>
      {children}
    </div>
  );
}
