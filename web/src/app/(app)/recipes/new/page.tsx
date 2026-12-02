import type { Metadata } from "next";
import Link from "@/components/link";
import { ChevronLeft } from "lucide-react";

import { loadCatalog } from "@/lib/catalog";

import { RecipeEditor } from "../recipe-editor";

export const metadata: Metadata = { title: "New recipe" };

export default async function NewRecipePage() {
  const { ingredients, recipes } = await loadCatalog();
  return (
    <div className="mx-auto grid max-w-3xl gap-6 [&>*]:min-w-0">
      <div className="grid gap-2">
        <Link href="/recipes" className="inline-flex min-h-8 w-fit items-center gap-1 rounded-sm text-sm font-medium text-fg-muted transition-colors hover:text-fg">
          <ChevronLeft aria-hidden className="size-4" />
          Recipes
        </Link>
        <h1 className="text-2xl font-semibold">New recipe</h1>
        <p className="max-w-[65ch] text-fg-muted">
          A recipe is a list of ingredients and how much it makes. Use one for a dish, or for something several dishes share, like a gravy.
        </p>
      </div>
      <RecipeEditor recipe={null} lines={[]} ingredients={ingredients} recipes={recipes} />
    </div>
  );
}
