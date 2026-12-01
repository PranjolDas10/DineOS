"use server";

import { redirect } from "next/navigation";

import { api, must } from "@/lib/api";

/** Rebuilds every order from the event log in the background, re-matching sold items to the
 * menu. Safe to run any number of times: the API's replay is idempotent. */
export async function rebuild() {
  must(await (await api()).POST("/v1/orders/replay"));
  redirect("/orders?rebuilt=1");
}

/** Puts a sold-but-unlisted item on the menu, then rebuilds so its past sales link to it.
 * `id` is made when the page renders, so a double click or a retry sends the same id and the
 * API answers 409 instead of creating the dish twice. */
export async function addToMenu(id: string, name: string, priceCents: number) {
  const client = await api(); // re-checks the session: a Server Action is a public endpoint
  const created = await client.POST("/v1/menu-items", { body: { id, name, price_cents: priceCents, portion_qty: 1 } });
  if (created.response.status !== 409) must(created);
  must(await client.POST("/v1/orders/replay"));
  redirect("/orders?rebuilt=1");
}

// The CSV upload, step by step. The file itself never passes through here: the browser PUTs it
// straight to storage with the URL from presignImport. These three calls only carry the bearer
// token (which the browser never holds) to the API.
export type Signed = { objectKey: string; uploadUrl: string } | { error: string };
export type ImportState = { id: string; status: "uploaded" | "imported" | "failed"; reason: string | null; ordersNew: number; ordersUpdated: number; duplicates: number };

async function detail(response: Response, fallback: string) {
  const body = await response.json().catch(() => null);
  return typeof body?.detail === "string" ? body.detail : fallback;
}

const state = (i: { id: string; status: string; error: string | null; orders_new: number | null; orders_updated: number | null; duplicates: number | null }): ImportState => ({
  id: i.id,
  status: i.status === "imported" || i.status === "failed" ? i.status : "uploaded",
  reason: i.error,
  ordersNew: i.orders_new ?? 0,
  ordersUpdated: i.orders_updated ?? 0,
  duplicates: i.duplicates ?? 0,
});

export async function presignImport(): Promise<Signed> {
  const { data, response } = await (await api()).POST("/v1/imports/upload-url");
  if (!data) return { error: await detail(response, "Couldn't start the upload. Try again.") };
  return { objectKey: data.object_key, uploadUrl: data.upload_url };
}

/** `id` is made in the browser once per file, so a retry after a lost reply is the same import
 * (the API returns the existing one instead of importing twice). */
export async function registerImport(id: string, objectKey: string): Promise<ImportState | { error: string }> {
  const { data, response } = await (await api()).POST("/v1/imports", { body: { id, source: "dineos", object_key: objectKey } });
  return data ? state(data) : { error: await detail(response, "Couldn't register the upload. Try again.") };
}

export async function importStatus(id: string): Promise<ImportState | { error: string }> {
  const { data, response } = await (await api()).GET("/v1/imports/{import_id}", { params: { path: { import_id: id } } });
  return data ? state(data) : { error: await detail(response, "Couldn't check the import.") };
}
