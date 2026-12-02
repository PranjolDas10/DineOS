import type { Metadata } from "next";
import Link from "@/components/link";
import { ChevronLeft } from "lucide-react";

import { api, must } from "@/lib/api";
import { loadCatalog } from "@/lib/catalog";

import { DishForm } from "../dish-form";

export const metadata: Metadata = { title: "New dish" };

export default async function NewDishPage() {
  const [{ ingredients, recipes }, dishes] = await Promise.all([
    loadCatalog(),
    (await api()).GET("/v1/menu-items", { params: { query: { limit: 200 } } }).then(must),
  ]);
  const categories = [...new Set(dishes.items.map((d) => d.category).filter((c): c is string => Boolean(c)))].sort();
  return (
    <div className="mx-auto grid max-w-3xl gap-6 [&>*]:min-w-0">
      <div className="grid gap-2">
        <Link href="/menu" className="inline-flex min-h-8 w-fit items-center gap-1 rounded-sm text-sm font-medium text-fg-muted transition-colors hover:text-fg">
          <ChevronLeft aria-hidden className="size-4" />
          Menu costs
        </Link>
        <h1 className="text-2xl font-semibold">New dish</h1>
        <p className="max-w-[65ch] text-fg-muted">Name it, price it, and say what goes in. DineOS works out what a plate costs and what you keep.</p>
      </div>
      <DishForm dish={null} ingredients={ingredients} recipes={recipes} categories={categories} />
    </div>
  );
}
