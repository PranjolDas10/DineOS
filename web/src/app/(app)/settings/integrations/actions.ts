"use server";

import { revalidatePath } from "next/cache";

import { api } from "@/lib/api";

export type SecretResult = { secret?: string; error?: string } | null;
export type ConnectResult = { error?: string; ok?: true } | null;

async function problem(response: Response, fallback: string) {
  const body = await response.json().catch(() => null);
  return typeof body?.detail === "string" ? body.detail : fallback;
}

// Every action calls api(), which re-checks the session: a Server Action is a public endpoint.
// The API refuses staff, so a forged call from a staff session fails there too.

export async function connectUberEats(_: ConnectResult, form: FormData): Promise<ConnectResult> {
  const client = await api();
  const { response } = await client.POST("/v1/integrations", {
    body: {
      provider: "uber_eats",
      external_store_id: String(form.get("store_id") ?? "").trim(),
      auto_accept: form.get("auto_accept") === "on",
    },
  });
  if (!response.ok) return { error: await problem(response, "Couldn't connect the store. Try again.") };
  revalidatePath("/settings/integrations");
  return { ok: true };
}

export async function setAutoAccept(id: string, autoAccept: boolean): Promise<string | null> {
  const client = await api();
  const { response } = await client.PATCH("/v1/integrations/{integration_id}", {
    params: { path: { integration_id: id } },
    body: { auto_accept: autoAccept },
  });
  revalidatePath("/settings/integrations");
  return response.ok ? null : await problem(response, "Couldn't save that. Try again.");
}

export async function disconnect(id: string): Promise<string | null> {
  const client = await api();
  const { response } = await client.DELETE("/v1/integrations/{integration_id}", {
    params: { path: { integration_id: id } },
  });
  revalidatePath("/settings/integrations");
  return response.ok ? null : await problem(response, "Couldn't disconnect. Try again.");
}

/** The secret goes back to the browser once, in this return value, and nowhere else. */
export async function enablePickup(): Promise<SecretResult> {
  const client = await api();
  const { data, response } = await client.POST("/v1/integrations", { body: { provider: "pickup", auto_accept: true } });
  if (!data) return { error: await problem(response, "Couldn't turn this on. Try again.") };
  revalidatePath("/settings/integrations");
  return { secret: data.secret ?? undefined };
}

export async function rotatePickupSecret(id: string): Promise<SecretResult> {
  const client = await api();
  const { data, response } = await client.POST("/v1/integrations/{integration_id}/rotate-secret", {
    params: { path: { integration_id: id } },
  });
  if (!data) return { error: await problem(response, "Couldn't rotate the secret. Try again.") };
  revalidatePath("/settings/integrations");
  return { secret: data.secret ?? undefined };
}
