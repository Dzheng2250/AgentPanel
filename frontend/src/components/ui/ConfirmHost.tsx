import { useEffect, useRef } from 'react';
import { AlertTriangle, Info } from 'lucide-react';
import { useConfirmStore, settleConfirm } from '../../stores/useConfirmStore';
import { Modal } from './Modal';
import { Button } from './Button';

export function ConfirmHost() {
  const opts = useConfirmStore(s => s.opts);
  const confirmRef = useRef<HTMLButtonElement>(null);

  // 打开时焦点落在确认按钮：Enter 确认、Esc 取消（Modal 壳处理 Esc）
  useEffect(() => {
    if (opts) {
      const raf = requestAnimationFrame(() => confirmRef.current?.focus());
      return () => cancelAnimationFrame(raf);
    }
  }, [opts]);

  if (!opts) return null;

  return (
    <Modal onClose={() => settleConfirm(false)} maxWidthClass="max-w-md">
      <div className="p-5">
        <div className="flex items-start gap-3">
          <div
            className={`w-9 h-9 rounded-lg flex items-center justify-center flex-shrink-0 border ${
              opts.danger
                ? 'bg-red-500/10 border-red-500/25 text-red-400'
                : 'bg-amber-500/10 border-amber-500/25 text-amber-400'
            }`}
          >
            {opts.danger ? <AlertTriangle size={18} /> : <Info size={18} />}
          </div>
          <div className="min-w-0 flex-1">
            <h3 className="font-display font-semibold text-slate-100">{opts.title}</h3>
            <p className="mt-1.5 text-sm text-slate-400 whitespace-pre-wrap leading-relaxed">
              {opts.message}
            </p>
          </div>
        </div>
        <div className="mt-5 flex justify-end gap-2">
          <Button variant="secondary" onClick={() => settleConfirm(false)}>
            {opts.cancelLabel || '取消'}
          </Button>
          <Button
            ref={confirmRef}
            variant={opts.danger ? 'danger' : 'primary'}
            onClick={() => settleConfirm(true)}
          >
            {opts.confirmLabel || '确认'}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
