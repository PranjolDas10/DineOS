"use server";

import { revalidatePath } from "next/cache";

import { api } from "@/lib/api";
import { saveError, type SaveError } from "@/lib/inventory";

export type DishFields = {
  name: string;
  price_cents: number;
  category: string | null;
  recipe_id: string | null;
  portion_qty: number;
};

function done(status: number, error: unknown): SaveError | null {
  const failed = saveError(status, error, "menu items");
  if (!failed) {
    revalidatePath("/menu");
    revalidatePath("/recipes");
  }
  return failed;
}

/** The client's id makes a retry (a double click, a flaky network) one dish. */
export async function createDish(id: string, fields: DishFields) {
  const { error, response } = await (await api()).POST("/v1/menu-items", { body: { id, ...fields } });
  return done(response.status, error);
}

export async function updateDish(id: string, version: number, fields: DishFields) {
  const { error, response } = await (await api()).PATCH("/v1/menu-items/{item_id}", {
    params: { path: { item_id: id }, header: { "if-match": `"${version}"` } },
    body: fields,
  });
  const failed = done(response.status, error);
  if (!failed) revalidatePath(`/menu/${id}`);
  return failed;
}
