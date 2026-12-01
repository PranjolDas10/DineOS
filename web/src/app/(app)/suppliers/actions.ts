"use server";

import { revalidatePath } from "next/cache";

import { api } from "@/lib/api";
import { saveError, type SaveError } from "@/lib/inventory";

export type SupplierFields = { name: string; phone: string | null; contact_name: string | null; email: string | null };

function done(status: number, error: unknown): SaveError | null {
  const failed = saveError(status, error, "suppliers");
  if (!failed) {
    revalidatePath("/suppliers");
    revalidatePath("/ingredients");
  }
  return failed;
}

export async function createSupplier(fields: SupplierFields) {
  const { error, response } = await (await api()).POST("/v1/suppliers", { body: fields });
  return done(response.status, error);
}

export async function updateSupplier(id: string, version: number, fields: Partial<SupplierFields> & { archived?: boolean }) {
  const { error, response } = await (await api()).PATCH("/v1/suppliers/{supplier_id}", {
    params: { path: { supplier_id: id }, header: { "if-match": `"${version}"` } },
    body: fields,
  });
  return done(response.status, error);
}
