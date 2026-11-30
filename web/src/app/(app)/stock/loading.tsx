// Skeleton in the page's shape: header and filter, the on-hand table, then the waste log.
export default function Loading() {
  return (
    <div role="status" className="mx-auto grid max-w-6xl animate-pulse gap-6">
      <span className="sr-only">Loading stock</span>
      <div className="flex items-end justify-between gap-4">
        <div className="grid gap-2">
          <div className="h-7 w-24 rounded-sm bg-surface-sunken" />
          <div className="h-5 w-64 rounded-sm bg-surface-sunken" />
        </div>
        <div className="h-9 w-56 rounded-md bg-surface-sunken" />
      </div>
      <div className="panel grid gap-px overflow-hidden bg-line">
        {Array.from({ length: 7 }, (_, i) => (
          <div key={i} className="h-12 bg-surface" />
        ))}
      </div>
      <div className="h-48 rounded-lg bg-surface-sunken" />
    </div>
  );
}
