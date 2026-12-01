// Skeleton in the page's shape: header, filter row, the ingredient table.
export default function Loading() {
  return (
    <div role="status" className="mx-auto grid max-w-6xl animate-pulse gap-6">
      <span className="sr-only">Loading ingredients</span>
      <div className="grid gap-2">
        <div className="h-7 w-36 rounded-sm bg-surface-sunken" />
        <div className="h-5 w-80 rounded-sm bg-surface-sunken" />
      </div>
      <div className="panel grid gap-px overflow-hidden bg-line">
        {Array.from({ length: 7 }, (_, i) => (
          <div key={i} className="h-12 bg-surface" />
        ))}
      </div>
    </div>
  );
}
