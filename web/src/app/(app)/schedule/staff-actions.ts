"use server";

import { revalidatePath } from "next/cache";

import { api } from "@/lib/api";
import { saveError, type SaveError } from "@/lib/inventory";

function done(status: number, error: unknown): SaveError | null {
  const failed = saveError(status, error, "staff");
  if (!failed) revalidatePath("/schedule");
  return failed;
}

/** The client's id makes a retry (a double click) one person. */
type StaffFields = { name: string; hourly_rate_cents: number; user_id: string | null };

export async function createStaff(id: string, fields: StaffFields) {
  const { error, response } = await (await api()).POST("/v1/staff", { body: { id, ...fields } });
  return done(response.status, error);
}

export async function updateStaff(id: string, version: number, fields: Partial<StaffFields> & { active?: boolean }) {
  const { error, response } = await (await api()).PATCH("/v1/staff/{staff_id}", {
    params: { path: { staff_id: id }, header: { "if-match": `"${version}"` } },
    body: fields,
  });
  return done(response.status, error);
}
