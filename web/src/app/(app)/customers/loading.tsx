// Skeleton in the page's shape: header, the repeat-rate card, then the list.
export default function Loading() {
  return (
    <div role="status" className="mx-auto grid max-w-6xl animate-pulse gap-6">
      <span className="sr-only">Loading customers</span>
      <div className="grid gap-2">
        <div className="h-7 w-36 rounded-sm bg-surface-sunken" />
        <div className="h-5 w-96 max-w-full rounded-sm bg-surface-sunken" />
      </div>
      <div className="h-56 rounded-lg bg-surface-sunken" />
      <div className="panel grid gap-px overflow-hidden bg-line">
        {Array.from({ length: 6 }, (_, i) => (
          <div key={i} className="h-12 bg-surface" />
        ))}
      </div>
    </div>
  );
}
