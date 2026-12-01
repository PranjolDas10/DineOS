"use client";

import { useEffect } from "react";
import { RefreshCw } from "lucide-react";
import { useRouter } from "next/navigation";

const EVERY_MS = 15_000;

/** Today's progress changes while people close up on their phones, so the page re-renders on the
 * server every 15 s (only while the tab is on show) and when the tab comes back. */
export function AutoRefresh() {
  const router = useRouter();
  useEffect(() => {
    const tick = () => document.visibilityState === "visible" && router.refresh();
    const timer = setInterval(tick, EVERY_MS);
    document.addEventListener("visibilitychange", tick);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [router]);
  return (
    <p className="badge bg-surface-sunken text-fg-muted">
      <RefreshCw aria-hidden className="size-3.5" />
      Updates every 15 s
    </p>
  );
}
