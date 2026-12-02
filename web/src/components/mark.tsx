/** The DineOS mark: a serving dome on a rule, with one green dot, the part you keep (the one brand use of `gain`).
 * Same drawing as design/brand/mark.svg, colored by theme tokens so it flips with light and dark.
 * Decorative; the wordmark next to it carries the name. */
export function Mark() {
  return (
    <svg aria-hidden viewBox="0 0 24 24" className="size-6 shrink-0">
      <rect width="24" height="24" rx="6" className="fill-primary" />
      <circle cx="12" cy="6.6" r="1.7" className="fill-gain" />
      <path d="M5.25 16A6.75 6.75 0 0 1 18.75 16Z" className="fill-on-primary" />
      <rect x="4" y="17.75" width="16" height="1.9" rx=".95" className="fill-on-primary" />
    </svg>
  );
}
