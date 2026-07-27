import { useEffect, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

// 统一模态壳：backdrop-blur 背景、scale-in 面板、Esc 关闭、滚动锁（引用计数防多实例）
// 通过 createPortal 渲染到 body —— 避免被祖先的 backdrop-filter / transform
// 形成的 containing block 捕获（Sidebar 有 backdrop-blur，fixed 定位会相对它而非视口）

let lockCount = 0;

function setBodyScrollLock(locked: boolean) {
  lockCount = Math.max(0, lockCount + (locked ? 1 : -1));
  document.body.style.overflow = lockCount > 0 ? 'hidden' : '';
}

export function Modal({ onClose, children, maxWidthClass = 'max-w-2xl', className = '' }: {
  onClose: () => void;
  children: ReactNode;
  maxWidthClass?: string;
  className?: string;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    setBodyScrollLock(true);
    return () => {
      window.removeEventListener('keydown', onKey);
      setBodyScrollLock(false);
    };
  }, [onClose]);

  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4" role="dialog" aria-modal="true">
      <div
        className="absolute inset-0 bg-ink-950/70 backdrop-blur-sm animate-fade-in"
        onClick={onClose}
      />
      <div
        className={`relative w-full ${maxWidthClass} max-h-[90vh] flex flex-col
          bg-ink-850 border border-line-strong rounded-xl shadow-lift animate-scale-in ${className}`}
      >
        {children}
      </div>
    </div>,
    document.body,
  );
}
