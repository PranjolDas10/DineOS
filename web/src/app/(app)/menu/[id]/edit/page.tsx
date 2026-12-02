import type { Metadata } from "next";
import Link from "@/components/link";
import { notFound } from "next/navigation";
import { ChevronLeft } from "lucide-react";

import { api, must } from "@/lib/api";
import { loadCatalog } from "@/lib/catalog";

import { DishForm } from "../../dish-form";

export const metadata: Metadata = { title: "Edit dish" };

export default async function EditDishPage({ params }: PageProps<"/menu/[id]/edit">) {
  const { id } = await params;
  const client = await api();
  const [dish, catalog, dishes] = await Promise.all([
    client.GET("/v1/menu-items/{item_id}", { params: { path: { item_id: id } } }),
    loadCatalog(),
    client.GET("/v1/menu-items", { params: { query: { limit: 200 } } }).then(must),
  ]);
  if ([404, 422].includes(dish.response.status)) notFound();
  const row = must(dish);
  const categories = [...new Set(dishes.items.map((d) => d.category).filter((c): c is string => Boolean(c)))].sort();
  return (
    <div className="mx-auto grid max-w-3xl gap-6 [&>*]:min-w-0">
      <div className="grid gap-2">
        <Link href={`/menu/${id}`} className="inline-flex min-h-8 w-fit items-center gap-1 rounded-sm text-sm font-medium text-fg-muted transition-colors hover:text-fg">
          <ChevronLeft aria-hidden className="size-4" />
          {row.name}
        </Link>
        <h1 className="text-2xl font-semibold">Edit dish</h1>
      </div>
      <DishForm key={row.version} dish={row} ingredients={catalog.ingredients} recipes={catalog.recipes} categories={categories} />
    </div>
  );
}
