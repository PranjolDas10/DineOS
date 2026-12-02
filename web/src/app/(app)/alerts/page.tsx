import type { Metadata } from "next";

import { api, must } from "@/lib/api";

import { AlertsList } from "./list";

export const metadata: Metadata = { title: "Alerts" };

// Owner at night: what happened today that needs a look. Newest first, unread marked.
export default async function AlertsPage() {
  const client = await api();
  const { items } = must(await client.GET("/v1/alerts", { params: { query: { limit: 100 } } }));
  return <AlertsList items={items} />;
}
