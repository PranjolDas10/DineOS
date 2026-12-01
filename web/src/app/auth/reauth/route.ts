import { NextResponse, type NextRequest } from "next/server";

import { ACCESS } from "@/lib/session";

/** The API refused a still-unexpired access token: the user's role changed or they were removed.
 * Drop it and start over; the proxy then refreshes, which brings the new role, or, for someone
 * removed, fails and signs them out. Server components can't change cookies, so api() sends the
 * browser here. */
export function GET(request: NextRequest) {
  const response = NextResponse.redirect(new URL("/", request.url));
  response.cookies.delete(ACCESS);
  return response;
}
