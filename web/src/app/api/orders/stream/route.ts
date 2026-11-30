import { cookies } from "next/headers";

import { ACCESS, API_URL } from "@/lib/session";

// The browser can't call the API itself (the token is in an httpOnly cookie), so this route
// opens the API's event stream with the token and passes the bytes through as they arrive.
// proxy.ts has already refreshed the access cookie if it had expired.
export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  const token = (await cookies()).get(ACCESS)?.value;
  if (!token) return new Response(null, { status: 401 });
  const headers: Record<string, string> = { Authorization: `Bearer ${token}`, Accept: "text/event-stream" };
  const last = request.headers.get("last-event-id");
  if (last) headers["Last-Event-ID"] = last;
  let upstream: Response;
  try {
    upstream = await fetch(`${API_URL}/v1/orders/stream`, { headers, signal: request.signal, cache: "no-store" });
  } catch {
    return new Response(null, { status: 503 }); // API down or restarting: the page polls and retries
  }
  if (!upstream.ok || !upstream.body) return new Response(null, { status: upstream.ok ? 502 : upstream.status });
  return new Response(upstream.body, {
    // no-transform: Next's gzip would otherwise buffer the stream.
    headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no" },
  });
}
