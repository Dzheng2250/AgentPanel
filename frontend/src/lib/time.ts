// 相对时间工具（纯展示，不改变任何数据流）

export function relTime(iso: string): string {
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return iso;

  const diff = Date.now() - t;
  if (diff < 60_000) return '刚刚';

  const min = Math.floor(diff / 60_000);
  if (min < 60) return `${min} 分钟前`;

  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr} 小时前`;

  const day = Math.floor(hr / 24);
  if (day < 30) return `${day} 天前`;

  const d = new Date(iso);
  return `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}
