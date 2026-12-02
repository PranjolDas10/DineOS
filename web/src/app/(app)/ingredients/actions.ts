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

/** Record what was last paid for a pack, without a receipt. History is append-only: a wrong
 * price is corrected by recording the right one. The client's id makes a retry one price. */
export async function addPrice(ingredientId: string, price: { id: string; supplier_id: string | null; pack_qty: number; pack_price_cents: number }) {
  const { error, response } = await (await api()).POST("/v1/ingredients/{ingredient_id}/prices", {
    params: { path: { ingredient_id: ingredientId } },
    body: price,
  });
  const failed = saveError(response.status, error, "prices");
  if (!failed) {
    revalidatePath(`/ingredients/${ingredientId}`);
    revalidatePath("/menu");
  }
  return failed;
}
