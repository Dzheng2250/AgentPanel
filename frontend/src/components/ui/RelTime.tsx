import { useEffect, useState } from 'react';
import { relTime } from '../../lib/time';

// 相对时间展示（"2 分钟前"），title 挂绝对时间；30s 自刷新。纯展示组件。

export function RelTime({ iso, className = '' }: { iso: string; className?: string }) {
  const [, setTick] = useState(0);

  useEffect(() => {
    const t = window.setInterval(() => setTick(x => x + 1), 30_000);
    return () => window.clearInterval(t);
  }, []);

  return (
    <time className={className} dateTime={iso} title={new Date(iso).toLocaleString()}>
      {relTime(iso)}
    </time>
  );
}
