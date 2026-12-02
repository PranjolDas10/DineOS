"use server";

import { revalidatePath } from "next/cache";

import { api } from "@/lib/api";
import { saveError, type SaveError } from "@/lib/inventory";
import type { Base } from "@/lib/recipe";

export type DraftLine = { ingredient_id: string | null; sub_recipe_id: string | null; qty: number };

export type Preview =
  | { ok: true; total: number | null; perUnit: string | null; unpriced: string[]; lineCosts: (number | null)[] }
  | { ok: false; message: string };

/** What the recipe would cost as typed (nothing is saved). Prices and sub-recipes are the real ones. */
export async function previewCost(recipeId: string | null, yieldQty: number, lines: DraftLine[]): Promise<Preview> {
  const { data, error, response } = await (await api()).POST("/v1/recipes/preview-cost", {
    body: { recipe_id: recipeId, yield_qty: yieldQty, lines },
  });
  if (!data) return { ok: false, message: saveError(response.status, error, "recipes")?.message ?? "Couldn't work out the cost." };
  return {
    ok: true,
    total: data.total_cents,
    perUnit: data.per_unit_cents,
    unpriced: data.unpriced_ingredient_ids,
    lineCosts: data.line_costs,
  };
}

export type Saved = { ok: true; id: string } | { ok: false; error: SaveError; version?: number };

const versionOf = (response: Response) => Number(response.headers.get("etag")?.replace(/\D/g, ""));

/** Save a recipe and its lines. Lines go first: they are the part that can be refused (a loop of
 * sub-recipes), and a refused save then changes nothing. A new recipe uses the client's id, so
 * pressing Save twice, or retrying after a failure, ends in one recipe. */
export async function saveRecipe(input: {
  id: string;
  version: number | null; // null = not saved yet
  name: string;
  yieldQty: number;
  yieldUnit: Base;
  lines: DraftLine[];
}): Promise<Saved> {
  const client = await api();
  let version = input.version;
  if (version === null) {
    const { data, error, response } = await client.POST("/v1/recipes", {
      body: { id: input.id, name: input.name, yield_qty: input.yieldQty, yield_unit: input.yieldUnit },
    });
    const failed = saveError(response.status, error, "recipes");
    if (failed || !data) return { ok: false, error: failed ?? { message: "The server didn't save this recipe. Try again." } };
    version = data.version;
  }

  const put = await client.PUT("/v1/recipes/{recipe_id}/lines", {
    params: { path: { recipe_id: input.id }, header: { "if-match": `"${version}"` } },
    body: { lines: input.lines },
  });
  const putFailed = saveError(put.response.status, put.error, "recipes");
  if (putFailed) return { ok: false, error: putFailed, version: input.version === null ? version : undefined };
  version = versionOf(put.response);

  // Name and yield last, with the version the lines just produced.
  const patch = await client.PATCH("/v1/recipes/{recipe_id}", {
    params: { path: { recipe_id: input.id }, header: { "if-match": `"${version}"` } },
    body: { name: input.name, yield_qty: input.yieldQty },
  });
  const patchFailed = saveError(patch.response.status, patch.error, "recipes");
  if (patchFailed) return { ok: false, error: patchFailed, version };
  revalidatePath("/recipes");
  revalidatePath("/menu");
  return { ok: true, id: input.id };
}

/** An ingredient made on the spot while building a recipe, with what was last paid for a pack if
 * the cook knows it (without a price the recipe can't be costed). Client ids make a retry safe. */
export async function createIngredientHere(input: {
  id: string;
  name: string;
  base_unit: Base;
  price: { id: string; pack_qty: number; pack_price_cents: number } | null;
}): Promise<{ ok: true } | { ok: false; error: SaveError }> {
  const client = await api();
  const made = await client.POST("/v1/ingredients", { body: { id: input.id, name: input.name, base_unit: input.base_unit, storage_area: "other" } });
  const failed = saveError(made.response.status, made.error, "ingredients");
  if (failed) return { ok: false, error: failed };
  if (input.price) {
    const priced = await client.POST("/v1/ingredients/{ingredient_id}/prices", {
      params: { path: { ingredient_id: input.id } },
      body: input.price,
    });
    const priceFailed = saveError(priced.response.status, priced.error, "prices");
    if (priceFailed) return { ok: false, error: priceFailed };
  }
  revalidatePath("/ingredients");
  return { ok: true };
}
