import type { Metadata } from "next";
import { redirect } from "next/navigation";

import { api, me, must } from "@/lib/api";

import { RestaurantForm } from "./restaurant-form";

export const metadata: Metadata = { title: "Restaurant" };

// Owner at night: fix a typo in the name or a wrong time zone from sign-up.
export default async function RestaurantPage() {
  const who = await me();
  if (who.role === "staff") redirect("/not-allowed");
  const restaurant = must(await (await api()).GET("/v1/restaurant"));
  return (
    <div className="rise mx-auto grid max-w-3xl gap-6 [&>*]:min-w-0">
      <div>
        <h1 className="text-2xl font-semibold">Restaurant</h1>
        <p className="text-fg-muted">The name your team sees, the clock your days run on, and the currency of every price.</p>
      </div>
      <section aria-label="Restaurant settings" className="panel p-5">
        <RestaurantForm restaurant={restaurant} canEdit={who.role === "owner"} />
      </section>
    </div>
  );
}
