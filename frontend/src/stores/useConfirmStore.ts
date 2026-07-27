import { create } from 'zustand';

// 全局确认对话框 —— Promise 化替代 window.confirm
// 用法：import { confirm } from '../../stores/useConfirmStore'
//       const ok = await confirm({ title: '删除任务', message: '...', danger: true });
// 注意：模块作用域内 import 的 confirm 会遮蔽 window.confirm（这是期望行为）

export interface ConfirmOptions {
  title: string;
  message: string;
  danger?: boolean;
  confirmLabel?: string;
  cancelLabel?: string;
}

interface ConfirmState {
  opts: ConfirmOptions | null;
  resolve: ((v: boolean) => void) | null;
}

export const useConfirmStore = create<ConfirmState>(() => ({
  opts: null,
  resolve: null,
}));

export function confirm(opts: ConfirmOptions | string): Promise<boolean> {
  // 单实例：新调用到来时，旧对话框按「取消」了结，避免悬挂
  const pending = useConfirmStore.getState().resolve;
  if (pending) pending(false);

  return new Promise(resolve => {
    useConfirmStore.setState({
      opts: typeof opts === 'string' ? { title: '请确认', message: opts } : opts,
      resolve,
    });
  });
}

export function settleConfirm(value: boolean) {
  // 幂等：先清空状态再 resolve（Esc / 背景点击也必须走这里，否则泄漏 Promise）
  const { resolve } = useConfirmStore.getState();
  useConfirmStore.setState({ opts: null, resolve: null });
  resolve?.(value);
}
