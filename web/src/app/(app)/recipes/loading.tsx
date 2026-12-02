// Skeleton in the page's shape: header, then the recipe table.
export default function Loading() {
  return (
    <div role="status" className="mx-auto grid max-w-6xl animate-pulse gap-6">
      <span className="sr-only">Loading recipes</span>
      <div className="grid gap-2">
        <div className="h-7 w-32 rounded-sm bg-surface-sunken" />
        <div className="h-5 w-96 max-w-full rounded-sm bg-surface-sunken" />
      </div>
      <div className="panel grid gap-px overflow-hidden bg-line">
        {Array.from({ length: 6 }, (_, i) => (
          <div key={i} className="h-12 bg-surface" />
        ))}
      </div>
    </div>
  );
}
