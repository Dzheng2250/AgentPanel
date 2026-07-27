// 加载骨架屏（shimmer），替代「加载中...」纯文字

export function Skeleton({ className = '' }: { className?: string }) {
  return <div className={`skeleton ${className}`} aria-hidden="true" />;
}

export function TaskCardSkeleton() {
  return (
    <div className="card p-4">
      <div className="flex justify-between items-start">
        <Skeleton className="h-4 w-52" />
        <Skeleton className="h-5 w-16" />
      </div>
      <Skeleton className="mt-3 h-3 w-3/5" />
      <div className="mt-4 flex gap-5">
        <Skeleton className="h-3 w-36" />
        <Skeleton className="h-3 w-24" />
        <Skeleton className="h-3 w-16" />
        <Skeleton className="h-3 w-20" />
      </div>
    </div>
  );
}

export function ListSkeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="space-y-2">
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="card p-3">
          <div className="flex justify-between">
            <Skeleton className="h-3 w-32" />
            <Skeleton className="h-4 w-14" />
          </div>
          <Skeleton className="mt-2 h-3 w-4/5" />
        </div>
      ))}
    </div>
  );
}

export function PageHeaderSkeleton() {
  return (
    <div className="px-6 py-4 border-b border-line">
      <Skeleton className="h-3 w-24" />
      <Skeleton className="mt-2.5 h-5 w-64" />
      <Skeleton className="mt-2 h-3 w-96 max-w-full" />
    </div>
  );
}
