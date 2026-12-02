"use server";

import { revalidatePath } from "next/cache";

import { api } from "@/lib/api";

type Role = "owner" | "manager" | "staff";
export type InviteResult = { url?: string; email?: string; emailed?: boolean; error?: string } | null;
export type ResetLinkResult = { url: string; emailed: boolean } | { error: string };

/** The API's problem+json detail. openapi-fetch has already read the body into `error`, so
 * the Response itself can't be read again. */
function problem(error: unknown, fallback: string) {
  const detail = (error as { detail?: unknown } | undefined)?.detail;
  return typeof detail === "string" ? detail : fallback;
}

export async function createInvite(_: InviteResult, form: FormData): Promise<InviteResult> {
  const client = await api(); // re-checks the session: a Server Action is a public endpoint
  const email = String(form.get("email") ?? "").trim();
  const { data, error } = await client.POST("/v1/auth/invites", {
    body: { email, role: String(form.get("role") ?? "staff") as Role },
  });
  if (!data) return { error: problem(error, "Couldn't create the invite. Try again.") };
  revalidatePath("/settings/team");
  return { url: data.url, email: data.email, emailed: data.emailed };
}

export async function revokeInvite(inviteId: string) {
  const client = await api();
  await client.DELETE("/v1/auth/invites/{invite_id}", { params: { path: { invite_id: inviteId } } });
  revalidatePath("/settings/team");
}

export async function setRole(userId: string, role: Role): Promise<string | null> {
  const client = await api();
  const { response, error } = await client.PATCH("/v1/auth/members/{user_id}", {
    params: { path: { user_id: userId } },
    body: { role },
  });
  revalidatePath("/settings/team");
  return response.ok ? null : problem(error, "Couldn't change the role.");
}

export async function removeMember(userId: string): Promise<string | null> {
  const client = await api();
  const { response, error } = await client.DELETE("/v1/auth/members/{user_id}", { params: { path: { user_id: userId } } });
  revalidatePath("/settings/team");
  return response.ok ? null : problem(error, "Couldn't remove this person.");
}

/** A reset link for a member who can't get email. Shown once, like an invite link. */
export async function makeResetLink(userId: string): Promise<ResetLinkResult> {
  const client = await api();
  const { data, error } = await client.POST("/v1/auth/members/{user_id}/reset-link", {
    params: { path: { user_id: userId } },
  });
  return data ? { url: data.url, emailed: data.emailed } : { error: problem(error, "Couldn't make a reset link.") };
}
