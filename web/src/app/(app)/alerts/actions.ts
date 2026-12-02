"use server";

import { revalidatePath } from "next/cache";

import { api } from "@/lib/api";

/** Marks every unread alert read and returns how many it couldn't. The API call is idempotent,
 * so a double click is harmless. */
export async function markAllRead(): Promise<number> {
  const client = await api(); // re-checks the session: a Server Action is a public endpoint
  // ponytail: 200 a click; past that the button stays and a second click clears the rest.
  const { data } = await client.GET("/v1/alerts", { params: { query: { unread: true, limit: 200 } } });
  const results = await Promise.all(
    (data?.items ?? []).map((a) => client.POST("/v1/alerts/{alert_id}/read", { params: { path: { alert_id: a.id } } })),
  );
  revalidatePath("/", "layout"); // the sidebar count lives in the layout
  return data ? results.filter((r) => !r.response.ok).length : 1;
}
