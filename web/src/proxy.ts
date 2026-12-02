import { NextResponse, type NextRequest } from "next/server";

import { ACCESS, REFRESH, authRequest, storeTokens, type Tokens } from "@/lib/session";

// Refresh tokens rotate and a reused one revokes the whole session. Parallel requests (prefetches)
// carry the same refresh cookie, so they share one refresh call instead of racing.
// shortcut: per-process map, fine for one Next server; a shared lock if it ever runs as N replicas.
const inflight = new Map<string, Promise<Tokens | null>>();

function refreshOnce(token: string): Promise<Tokens | null> {
  let pending = inflight.get(token);
  if (!pending) {
    pending = authRequest("refresh", { refresh_token: token }).then((r) => (r.ok ? r.json() : null));
    inflight.set(token, pending);
    // Long enough for one page's parallel prefetches; short, because while it is cached a
    // copied old refresh cookie gets the new pair instead of tripping reuse detection.
    setTimeout(() => inflight.delete(token), 5_000);
  }
  return pending;
}

export async function proxy(request: NextRequest) {
  // Signed-out pages: sign in, create a restaurant, accept an invite, reset a password.
  const path = request.nextUrl.pathname;
  const isPublic =
    ["/login", "/signup", "/forgot-password"].includes(path) ||
    path.startsWith("/invite/") ||
    path.startsWith("/reset-password/");
  if (isPublic || request.cookies.has(ACCESS)) return NextResponse.next();

  const refresh = request.cookies.get(REFRESH)?.value;
  const tokens = refresh ? await refreshOnce(refresh) : null;
  if (!tokens) {
    const response = NextResponse.redirect(new URL("/login", request.url));
    response.cookies.delete(REFRESH);
    return response;
  }
  // Hand the new access token to this request's server components, and the browser for the next.
  // Both: a server action in this request (e.g. switching restaurants) must not send the spent
  // refresh token, which the API would treat as reuse and revoke the session.
  request.cookies.set(ACCESS, tokens.access_token);
  request.cookies.set(REFRESH, tokens.refresh_token);
  const response = NextResponse.next({ request: { headers: request.headers } });
  storeTokens(response.cookies, tokens);
  return response;
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|icon.svg|favicon.ico|apple-icon.png).*)"],
};
