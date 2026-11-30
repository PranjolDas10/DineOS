import { cookies } from "next/headers";

import { ACCESS, API_URL } from "@/lib/session";

// The browser can't call the API itself (the token is in an httpOnly cookie), so this route
// opens the API's event stream with the token and passes the bytes through untouched, as they
// arrive. proxy.ts has already refreshed the access cookie if it had expired.
export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  const token = (await cookies()).get(ACCESS)?.value;
  if (!token) return new Response(null, { status: 401 });
  const headers: Record<string, string> = { Authorization: `Bearer ${token}`, Accept: "text/event-stream" };
  const last = request.headers.get("last-event-id");
  if (last) headers["Last-Event-ID"] = last;
  const upstream = await fetch(`${API_URL}/v1/orders/stream`, { headers, signal: request.signal, cache: "no-store" });
  if (!upstream.ok || !upstream.body) return new Response(null, { status: upstream.status === 200 ? 502 : upstream.status });
  return new Response(upstream.body, {
    headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no" },
  });
}
