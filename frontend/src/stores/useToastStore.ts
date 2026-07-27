import { create } from 'zustand';

// 全局 Toast —— 替代 window.alert 的轻量反馈层
// 模块级助手 toast.success/error/info 可在任意位置调用（无需 hook / Provider）

export type ToastKind = 'success' | 'error' | 'info';

export interface ToastItem {
  id: number;
  kind: ToastKind;
  message: string;
}

interface ToastState {
  toasts: ToastItem[];
  push: (kind: ToastKind, message: string) => void;
  dismiss: (id: number) => void;
}

let seq = 0;

export const useToastStore = create<ToastState>(set => ({
  toasts: [],
  push: (kind, message) => {
    const id = ++seq;
    // 最多保留最近 4 条
    set(s => ({ toasts: [...s.toasts.slice(-3), { id, kind, message }] }));
    const ttl = kind === 'error' ? 5200 : 3200;
    window.setTimeout(() => {
      set(s => ({ toasts: s.toasts.filter(t => t.id !== id) }));
    }, ttl);
  },
  dismiss: id => set(s => ({ toasts: s.toasts.filter(t => t.id !== id) })),
}));

export const toast = {
  success: (message: string) => useToastStore.getState().push('success', message),
  error: (message: string) => useToastStore.getState().push('error', message),
  info: (message: string) => useToastStore.getState().push('info', message),
};
