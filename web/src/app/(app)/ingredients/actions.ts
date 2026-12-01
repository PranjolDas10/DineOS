"use server";

import { revalidatePath } from "next/cache";

import { api } from "@/lib/api";
import { saveError, type Area, type SaveError } from "@/lib/inventory";

export type IngredientFields = {
  name: string;
  default_supplier_id: string | null;
  par_level: number | null;
  reorder_point: number | null;
  storage_area: Area;
};

function done(status: number, error: unknown): SaveError | null {
  const failed = saveError(status, error, "ingredients");
  if (!failed) {
    revalidatePath("/ingredients");
    revalidatePath("/stock");
  }
  return failed;
}

export async function createIngredient(fields: IngredientFields & { base_unit: "g" | "ml" | "each" }) {
  const { error, response } = await (await api()).POST("/v1/ingredients", { body: fields });
  return done(response.status, error);
}

export async function updateIngredient(id: string, version: number, fields: Partial<IngredientFields> & { archived?: boolean }) {
  const { error, response } = await (await api()).PATCH("/v1/ingredients/{ingredient_id}", {
    params: { path: { ingredient_id: id }, header: { "if-match": `"${version}"` } },
    body: fields,
  });
  return done(response.status, error);
}
