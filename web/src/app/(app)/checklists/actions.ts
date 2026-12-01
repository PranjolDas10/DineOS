"use server";

import { revalidatePath } from "next/cache";

import { api } from "@/lib/api";

type Item = { id: string; label: string };
type Fields = { name: string; days_of_week: number[]; due_minutes: number; items: Item[] };

/** Turns an API problem into a sentence for the dialog; null means it worked. */
function problem(status: number, error: unknown): string | null {
  if (status < 300) {
    revalidatePath("/checklists");
    return null;
  }
  if (status === 403) return "Only an owner or manager can change checklists.";
  if (status === 412) return "This checklist changed since the page loaded. Close this and open it again.";
  const detail = (error as { detail?: unknown } | undefined)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && typeof detail[0]?.msg === "string") return detail[0].msg.replace(/^Value error, /, "");
  return "The server didn't save this checklist. Try again.";
}

export async function createTemplate(fields: Fields) {
  const { error, response } = await (await api()).POST("/v1/checklists/templates", { body: fields });
  return problem(response.status, error);
}

export async function updateTemplate(id: string, version: number, fields: Partial<Fields> & { active?: boolean }) {
  const { error, response } = await (await api()).PATCH("/v1/checklists/templates/{template_id}", {
    params: { path: { template_id: id }, header: { "if-match": `"${version}"` } },
    body: fields,
  });
  return problem(response.status, error);
}
