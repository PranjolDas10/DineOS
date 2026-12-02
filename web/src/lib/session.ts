import { headers } from "next/headers";

// Tokens live in httpOnly cookies set by this Next server; browser JavaScript never sees them.
export const API_URL = process.env.API_URL ?? "http://localhost:8000";
export const ACCESS = "dineos_access";
export const REFRESH = "dineos_refresh";

export type Tokens = { access_token: string; refresh_token: string; expires_in: number };

type CookieJar = {
  set(name: string, value: string, options: Record<string, unknown>): unknown;
};

export function storeTokens(jar: CookieJar, tokens: Tokens) {
  const base = {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    path: "/",
  };
  // Expire the access cookie a little early: no cookie means "refresh first" to the proxy.
  jar.set(ACCESS, tokens.access_token, { ...base, maxAge: Math.max(tokens.expires_in - 30, 0) });
  jar.set(REFRESH, tokens.refresh_token, { ...base, maxAge: 60 * 60 * 24 * 30 });
}

/** The browser's IP: the last X-Forwarded-For entry, which the reverse proxy in front of this
 * server (Caddy) wrote itself, so the browser can't forge it. Null outside a request. */
async function browserIp(): Promise<string | null> {
  try {
    const forwarded = (await headers()).get("x-forwarded-for");
    return forwarded?.split(",").at(-1)?.trim() || null;
  } catch {
    return null;
  }
}

/** Sign-in calls come from this server, so the API would see one IP for every browser and its
 * per-IP limits would lock everyone out together. Pass the browser's IP, vouched for by the
 * secret only this server and the API share. */
export async function clientIpHeaders(): Promise<Record<string, string>> {
  const secret = process.env.BFF_SHARED_SECRET;
  const ip = secret ? await browserIp() : null;
  return secret && ip ? { "X-DineOS-BFF": secret, "X-DineOS-Client-IP": ip } : {};
}

export async function authRequest(path: string, body: object): Promise<Response> {
  return fetch(`${API_URL}/v1/auth/${path}`, {
    method: "POST",
    headers: { "content-type": "application/json", ...(await clientIpHeaders()) },
    body: JSON.stringify(body),
    cache: "no-store",
  });
}
