"use server";

import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { revalidatePath } from "next/cache";

import { ACCESS, REFRESH, authRequest, storeTokens } from "@/lib/session";

const UNREACHABLE = "Can't reach the DineOS server right now. Try again in a moment.";
const TOO_MANY = "Too many attempts. Wait a minute, then try again.";

async function detail(response: Response): Promise<string | null> {
  const body = await response.json().catch(() => null);
  return typeof body?.detail === "string" ? body.detail : null;
}

export async function login(_: string | null, form: FormData): Promise<string | null> {
  const response = await authRequest("login", {
    email: String(form.get("email") ?? ""),
    password: String(form.get("password") ?? ""),
  }).catch(() => null);
  if (response?.status === 401) return "That email and password don't match. Check both and try again.";
  if (response?.status === 403) return "This account isn't part of any restaurant any more. Ask an owner for a new invite.";
  if (response?.status === 429) return TOO_MANY;
  if (!response?.ok) return UNREACHABLE;
  storeTokens(await cookies(), await response.json());
  redirect("/");
}

export async function signup(_: string | null, form: FormData): Promise<string | null> {
  const response = await authRequest("signup", {
    restaurant: String(form.get("restaurant") ?? ""),
    timezone: String(form.get("timezone") ?? ""),
    currency: String(form.get("currency") ?? "USD"),
    email: String(form.get("email") ?? ""),
    password: String(form.get("password") ?? ""),
    tenant_id: String(form.get("tenant_id") ?? "") || undefined,
  }).catch(() => null);
  if (response?.status === 409 || response?.status === 422) {
    return (await detail(response)) ?? "Check the fields and try again.";
  }
  if (response?.status === 429) return TOO_MANY;
  if (!response?.ok) return UNREACHABLE;
  storeTokens(await cookies(), await response.json());
  redirect("/");
}

export async function acceptInvite(_: string | null, form: FormData): Promise<string | null> {
  const response = await authRequest("invites/accept", {
    token: String(form.get("token") ?? ""),
    password: String(form.get("password") ?? ""),
  }).catch(() => null);
  if (response?.status === 401) return "That's not this account's password. Try again.";
  if (response?.status === 410 || response?.status === 422) {
    return (await detail(response)) ?? "This invite can't be used.";
  }
  if (response?.status === 429) return TOO_MANY;
  if (!response?.ok) return UNREACHABLE;
  storeTokens(await cookies(), await response.json());
  redirect("/");
}

/** Always the same answer: the API doesn't say whether the email has an account. */
export type ResetRequest = { sentTo: string } | { error: string } | null;

export async function requestReset(_: ResetRequest, form: FormData): Promise<ResetRequest> {
  const email = String(form.get("email") ?? "").trim();
  const response = await authRequest("password-reset", { email }).catch(() => null);
  if (response?.status === 429) return { error: TOO_MANY };
  if (response?.status === 422) return { error: "Enter the email you sign in with." };
  if (!response?.ok) return { error: UNREACHABLE };
  return { sentTo: email };
}

export async function resetPassword(_: string | null, form: FormData): Promise<string | null> {
  const response = await authRequest("password-reset/confirm", {
    token: String(form.get("token") ?? ""),
    password: String(form.get("password") ?? ""),
  }).catch(() => null);
  if (response?.status === 410 || response?.status === 422 || response?.status === 403) {
    return (await detail(response)) ?? "This link can't be used. Ask for a new one.";
  }
  if (response?.status === 429) return TOO_MANY;
  if (!response?.ok) return UNREACHABLE;
  storeTokens(await cookies(), await response.json());
  redirect("/");
}

/** Trades this session's refresh token for one in another restaurant (the old one is spent). */
export async function switchRestaurant(tenantId: string) {
  const jar = await cookies();
  const refresh = jar.get(REFRESH)?.value;
  if (!refresh) redirect("/login");
  const response = await authRequest("switch", { refresh_token: refresh, tenant_id: tenantId }).catch(() => null);
  if (response?.status === 401) redirect("/login");
  // 403 (removed from that restaurant meanwhile), 429 or no server: stay put, with a fresh list.
  if (response?.ok) storeTokens(jar, await response.json());
  revalidatePath("/", "layout");
  redirect("/");
}

export async function logout() {
  const jar = await cookies();
  const refresh = jar.get(REFRESH)?.value;
  // Revoke server-side too, so a copied refresh cookie stops working. Best effort: sign out anyway.
  if (refresh) await authRequest("logout", { refresh_token: refresh }).catch(() => null);
  jar.delete(ACCESS);
  jar.delete(REFRESH);
  redirect("/login");
}
