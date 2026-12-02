import "server-only";

import { cache } from "react";
import createClient from "openapi-fetch";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import type { components, paths } from "./api-schema";
import { ACCESS, API_URL, clientIpHeaders } from "./session";

export type Schemas = components["schemas"];

/** Typed API client for the signed-in owner. Server-side only: the token never reaches the browser. */
export async function api() {
  const token = (await cookies()).get(ACCESS)?.value;
  if (!token) redirect("/login");
  const client = createClient<paths>({
    baseUrl: API_URL,
    // The browser IP too, for the per-IP limit on password checks (change password).
    headers: { Authorization: `Bearer ${token}`, ...(await clientIpHeaders()) },
    cache: "no-store",
  });
  client.use({
    onResponse({ response }) {
      // The API checks the membership on every request: a changed role or removal is a 401 here.
      if (response.status === 401) redirect("/auth/reauth");
    },
  });
  return client;
}

/** Unwraps an API result; errors reach the route's error boundary, which offers a retry. */
export function must<T>(result: { data?: T; error?: unknown; response: Response }): T {
  // A page this role can't see is not an outage: say so instead of "didn't load, try again".
  // (A removed member gets a 401 from every call, handled in api() above, so a 403 is the role.)
  if (result.response.status === 403) redirect("/not-allowed");
  if (result.data === undefined) {
    throw new Error(`API ${result.response.status} on ${new URL(result.response.url).pathname}`);
  }
  return result.data;
}

/** The signed-in restaurant and its local date. React's cache() makes it one request per page
 * render, however many components (the layout, the page) ask. */
export const me = cache(async () => must(await (await api()).GET("/v1/auth/me")));
