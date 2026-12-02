import { NextResponse, type NextRequest } from "next/server";

import { ACCESS, API_URL } from "@/lib/session";

/** Uber sends the restaurant back here after its sign-in, with ?code=&state= (or ?error=).
 * Finishing it with this browser's own session is what stops a sign-in started by someone
 * else from attaching stores to the wrong restaurant: the API checks state against the caller. */
export async function GET(request: NextRequest) {
  const done = (result: Record<string, string>) =>
    NextResponse.redirect(new URL(`/settings/integrations?${new URLSearchParams(result)}#uber-heading`, request.url));
  const params = request.nextUrl.searchParams;
  const code = params.get("code");
  const state = params.get("state");
  const token = request.cookies.get(ACCESS)?.value;
  if (!code || !state) return done({ uber: "cancelled" });
  if (!token) return NextResponse.redirect(new URL("/login", request.url));
  const response = await fetch(`${API_URL}/v1/integrations/uber-eats/complete`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ code, state }),
    cache: "no-store",
  }).catch(() => null);
  // Only a status code travels back: the page picks the words, so a crafted link can't put
  // arbitrary text on our page.
  if (!response?.ok) return done({ uber: "error", status: String(response?.status ?? 0) });
  const result: { connected: string[]; taken: string[] } = await response.json();
  return done({ uber: "done", connected: String(result.connected.length), taken: String(result.taken.length) });
}
