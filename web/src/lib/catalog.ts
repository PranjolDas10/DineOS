import "server-only";

import { api, must, type Schemas } from "./api";

/** Every ingredient (archived too: an old recipe may still use one) and every recipe, for the
 * pickers on the recipe and dish pages. Pages of 200 until the API says there are no more. */
export async function loadCatalog(): Promise<{ ingredients: Schemas["IngredientOut"][]; recipes: Schemas["RecipeOut"][] }> {
  const client = await api();
  const ingredients: Schemas["IngredientOut"][] = [];
  const recipes: Schemas["RecipeOut"][] = [];
  let cursor: string | undefined;
  do {
    const page = must(await client.GET("/v1/ingredients", { params: { query: { limit: 200, include_archived: true, cursor } } }));
    ingredients.push(...page.items);
    cursor = page.next_cursor ?? undefined;
  } while (cursor);
  do {
    const page = must(await client.GET("/v1/recipes", { params: { query: { limit: 200, cursor } } }));
    recipes.push(...page.items);
    cursor = page.next_cursor ?? undefined;
  } while (cursor);
  return { ingredients, recipes };
}
