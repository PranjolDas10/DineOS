// Skeleton in the page's shape: header, today's checklist, the history log.
export default function Loading() {
  return (
    <div role="status" className="mx-auto grid max-w-6xl animate-pulse gap-6">
      <span className="sr-only">Loading checklists</span>
      <div className="flex items-end justify-between gap-4">
        <div className="grid gap-2">
          <div className="h-7 w-36 rounded-sm bg-surface-sunken" />
          <div className="h-5 w-72 rounded-sm bg-surface-sunken" />
        </div>
        <div className="h-6 w-36 rounded-full bg-surface-sunken" />
      </div>
      <div className="h-5 w-40 rounded-sm bg-surface-sunken" />
      <div className="panel grid gap-px overflow-hidden bg-line">
        <div className="h-16 bg-surface" />
        {Array.from({ length: 5 }, (_, i) => (
          <div key={i} className="h-14 bg-surface" />
        ))}
      </div>
      <div className="h-56 rounded-lg bg-surface-sunken" />
    </div>
  );
}
