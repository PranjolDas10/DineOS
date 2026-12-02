"use client";

import NextLink from "next/link";
import { useState, type ComponentProps } from "react";

/** next/link that prefetches on intent (pointer over, focus or touch), not when it scrolls into
 * view. A page with 13 sidebar links and a table of row links made 26 to 71 prefetch requests on
 * load; most were never clicked. On intent it prefetches the whole page (`prefetch={true}`), so
 * the click usually lands on a page that is already there. Pass `prefetch` to choose yourself. */
export default function Link({ prefetch, onPointerEnter, onFocus, onTouchStart, ...props }: ComponentProps<typeof NextLink>) {
  const [intent, setIntent] = useState(false);
  if (prefetch !== undefined) return <NextLink prefetch={prefetch} onPointerEnter={onPointerEnter} onFocus={onFocus} onTouchStart={onTouchStart} {...props} />;
  return (
    <NextLink
      {...props}
      prefetch={intent}
      onPointerEnter={(e) => {
        setIntent(true);
        onPointerEnter?.(e);
      }}
      onFocus={(e) => {
        setIntent(true);
        onFocus?.(e);
      }}
      onTouchStart={(e) => {
        setIntent(true);
        onTouchStart?.(e);
      }}
    />
  );
}
