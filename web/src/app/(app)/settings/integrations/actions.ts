"use server";

import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";

import { api } from "@/lib/api";

export type SecretResult = { secret?: string; error?: string } | null;
export type ConnectResult = { error?: string; ok?: true } | null;

/** The API's problem+json detail. openapi-fetch has already read the body into `error`, so
 * the Response itself can't be read again. */
function problem(error: unknown, fallback: string) {
  const detail = (error as { detail?: unknown } | undefined)?.detail;
  return typeof detail === "string" ? detail : fallback;
}

// Every action calls api(), which re-checks the session: a Server Action is a public endpoint.
// The API refuses staff, so a forged call from a staff session fails there too.

/** Step 1 of connecting Uber Eats: off to Uber's sign-in. Uber sends the browser back to
 * ./uber-callback, which finishes it. Signing in to Uber is the proof the stores are yours. */
export async function startUberConnect(): Promise<ConnectResult> {
  const client = await api();
  const { data, error } = await client.POST("/v1/integrations/uber-eats/authorize");
  if (!data) return { error: problem(error, "Couldn't reach Uber. Try again.") };
  redirect(data.authorize_url);
}

export async function setAutoAccept(id: string, autoAccept: boolean): Promise<string | null> {
  const client = await api();
  const { response, error } = await client.PATCH("/v1/integrations/{integration_id}", {
    params: { path: { integration_id: id } },
    body: { auto_accept: autoAccept },
  });
  revalidatePath("/settings/integrations");
  return response.ok ? null : problem(error, "Couldn't save that. Try again.");
}

export async function disconnect(id: string): Promise<string | null> {
  const client = await api();
  const { response, error } = await client.DELETE("/v1/integrations/{integration_id}", {
    params: { path: { integration_id: id } },
  });
  revalidatePath("/settings/integrations");
  return response.ok ? null : problem(error, "Couldn't disconnect. Try again.");
}

/** The secret goes back to the browser once, in this return value, and nowhere else. */
export async function enablePickup(): Promise<SecretResult> {
  const client = await api();
  const { data, error } = await client.POST("/v1/integrations", { body: { provider: "pickup", auto_accept: true } });
  if (!data) return { error: problem(error, "Couldn't turn this on. Try again.") };
  revalidatePath("/settings/integrations");
  return { secret: data.secret ?? undefined };
}

export async function rotatePickupSecret(id: string): Promise<SecretResult> {
  const client = await api();
  const { data, error } = await client.POST("/v1/integrations/{integration_id}/rotate-secret", {
    params: { path: { integration_id: id } },
  });
  if (!data) return { error: problem(error, "Couldn't rotate the secret. Try again.") };
  revalidatePath("/settings/integrations");
  return { secret: data.secret ?? undefined };
}
