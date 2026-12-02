"use server";

import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { api } from "@/lib/api";
import { ACCESS, REFRESH, storeTokens } from "@/lib/session";

export type PasswordResult = { done: true } | { error: string } | null;

export async function changePassword(_: PasswordResult, form: FormData): Promise<PasswordResult> {
  const client = await api();
  const { data, error, response } = await client.POST("/v1/auth/password", {
    body: {
      current_password: String(form.get("current") ?? ""),
      new_password: String(form.get("new") ?? ""),
    },
  });
  if (data) {
    // The old pair is revoked with every other session; this browser keeps the new one.
    storeTokens(await cookies(), data);
    return { done: true };
  }
  if (response.status === 429) return { error: "Too many attempts. Wait a minute, then try again." };
  const detail = (error as { detail?: unknown } | undefined)?.detail;
  return { error: typeof detail === "string" ? detail : "Couldn't change the password. Try again." };
}

/** Returns an error only if the server didn't confirm: never claim devices are signed out when they aren't. */
export async function signOutEverywhere(): Promise<string | null> {
  const client = await api();
  const { response } = await client.POST("/v1/auth/logout-all").catch(() => ({ response: null }));
  if (!response?.ok) return "Couldn't sign out the other devices. Try again in a moment.";
  const jar = await cookies();
  jar.delete(ACCESS);
  jar.delete(REFRESH);
  redirect("/login");
}
