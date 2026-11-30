"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { LoaderCircle, Radio, RefreshCw } from "lucide-react";

const POLL_MS = 15_000;

const STATES = {
  connecting: { label: "Connecting…", icon: LoaderCircle, className: "bg-surface-sunken text-fg-muted" },
  live: { label: "Live", icon: Radio, className: "bg-ok-bg text-ok" },
  polling: { label: "Reconnecting, checking every 15 s", icon: RefreshCw, className: "bg-warn-bg text-warn" },
} as const;

/** Keeps today's Orders page current. Each order change arrives on the event stream and the
 * page re-renders on the server (router.refresh), so the list, totals, channels and the hour
 * chart all update from one source of truth. While the stream is down it polls instead. */
export function LiveOrders() {
  const router = useRouter();
  const [state, setState] = useState<keyof typeof STATES>("connecting");
  const pending = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    // A burst of changes (an import) becomes one refresh.
    const refresh = () => {
      if (pending.current) return;
      pending.current = setTimeout(() => {
        pending.current = null;
        router.refresh();
      }, 300);
    };
    const source = new EventSource("/api/orders/stream");
    source.onopen = () => setState("live");
    source.addEventListener("order", refresh);
    // EventSource reconnects by itself, sending Last-Event-ID; until then, poll.
    source.onerror = () => setState("polling");
    const poll = setInterval(() => {
      if (source.readyState !== EventSource.OPEN) router.refresh();
    }, POLL_MS);
    return () => {
      source.close();
      clearInterval(poll);
      if (pending.current) clearTimeout(pending.current);
    };
  }, [router]);

  const s = STATES[state];
  return (
    <p role="status" className={`badge ${s.className}`}>
      <s.icon aria-hidden className="size-3.5" />
      {s.label}
    </p>
  );
}
