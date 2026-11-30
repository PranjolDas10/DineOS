"use client";

import { useEffect, useState } from "react";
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

  useEffect(() => {
    let source: EventSource | null = null;
    let pending: ReturnType<typeof setTimeout> | null = null;
    let retry: ReturnType<typeof setTimeout> | null = null;
    let backoff = 3_000;
    let stopped = false;

    // A burst of changes (an import) becomes one refresh.
    const refresh = () => {
      if (pending) return;
      pending = setTimeout(() => {
        pending = null;
        router.refresh();
      }, 300);
    };
    const connect = () => {
      source = new EventSource("/api/orders/stream");
      source.onopen = () => {
        backoff = 3_000;
        setState("live");
        refresh(); // whatever changed while disconnected
      };
      source.addEventListener("order", refresh);
      source.onerror = () => {
        setState("polling");
        // A dropped connection retries by itself (with Last-Event-ID). A refused one (server
        // restarting, token expired) closes for good, so open a new one, backing off.
        if (source?.readyState === EventSource.CLOSED && !stopped) {
          source.close();
          retry = setTimeout(connect, backoff);
          backoff = Math.min(backoff * 2, 60_000);
        }
      };
    };
    connect();
    const poll = setInterval(() => {
      if (source?.readyState !== EventSource.OPEN) router.refresh();
    }, POLL_MS);
    return () => {
      stopped = true;
      source?.close();
      clearInterval(poll);
      if (pending) clearTimeout(pending);
      if (retry) clearTimeout(retry);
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
