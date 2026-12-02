import type { Metadata } from "next";
import Link from "@/components/link";
import { notFound } from "next/navigation";
import { ChevronLeft } from "lucide-react";

import { api, must } from "@/lib/api";
import { loadCatalog } from "@/lib/catalog";

import { RecipeEditor } from "../recipe-editor";

export const metadata: Metadata = { title: "Edit recipe" };

export default async function EditRecipePage({ params }: PageProps<"/recipes/[id]">) {
  const { id } = await params;
  const client = await api();
  const [recipe, lines, catalog, dishes] = await Promise.all([
    client.GET("/v1/recipes/{recipe_id}", { params: { path: { recipe_id: id } } }),
    client.GET("/v1/recipes/{recipe_id}/lines", { params: { path: { recipe_id: id } } }),
    loadCatalog(),
    client.GET("/v1/menu-items", { params: { query: { limit: 200 } } }).then(must),
  ]);
  if ([404, 422].includes(recipe.response.status)) notFound();
  const row = must(recipe);
  const usedBy = dishes.items.filter((d) => d.recipe_id === id);

  return (
    <div className="mx-auto grid max-w-3xl gap-6 [&>*]:min-w-0">
      <div className="grid gap-2">
        <Link href="/recipes" className="inline-flex min-h-8 w-fit items-center gap-1 rounded-sm text-sm font-medium text-fg-muted transition-colors hover:text-fg">
          <ChevronLeft aria-hidden className="size-4" />
          Recipes
        </Link>
        <h1 className="text-2xl font-semibold">{row.name}</h1>
        <p className="max-w-[65ch] text-fg-muted">
          {usedBy.length
            ? `Used by ${usedBy.map((d) => d.name).join(", ")}. Changing it changes what those dishes cost.`
            : "Not linked to a dish yet. Link it from a dish's page."}
        </p>
      </div>
      <RecipeEditor key={row.version} recipe={row} lines={must(lines).lines} ingredients={catalog.ingredients} recipes={catalog.recipes} />
    </div>
  );
}
