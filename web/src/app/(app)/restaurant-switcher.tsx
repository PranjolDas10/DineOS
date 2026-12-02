"use client";

import Link from "@/components/link";
import { useTransition } from "react";
import { Check, ChevronsUpDown, Plus } from "lucide-react";

import { switchRestaurant } from "../actions";
import type { Restaurant } from "./command-menu";

const ROLE = { owner: "Owner", manager: "Manager", staff: "Staff" } as const;

/** The sidebar's restaurant card, which opens a list of the account's restaurants. A native
 * popover gives light dismiss, Esc and top-layer stacking without a library. */
export function RestaurantSwitcher({
  current,
  email,
  role,
  restaurants,
}: {
  current: string;
  email: string | null | undefined;
  role: keyof typeof ROLE;
  restaurants: (Restaurant & { role: keyof typeof ROLE })[];
}) {
  const [pending, start] = useTransition();
  const name = restaurants.find((r) => r.tenant_id === current)?.restaurant ?? "";
  return (
    <>
      <button
        type="button"
        popoverTarget="restaurants"
        aria-label={`${name}, ${ROLE[role]}. Switch restaurant`}
        className="flex w-full min-w-0 cursor-pointer items-center gap-2.5 rounded-md px-1.5 py-1 text-left transition-colors hover:bg-surface-sunken"
      >
        <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-md bg-surface-sunken text-sm font-semibold text-fg">
          {name.slice(0, 1).toUpperCase()}
        </span>
        <span className="min-w-0 flex-1 text-sm">
          <span className="block truncate font-medium" title={name}>
            {name}
          </span>
          <span className="block truncate text-fg-muted" title={email ?? undefined}>
            {ROLE[role]}
            {email ? ` · ${email}` : ""}
          </span>
        </span>
        <ChevronsUpDown aria-hidden className="size-4 shrink-0 text-fg-muted" />
      </button>
      <div
        id="restaurants"
        popover="auto"
        className="panel m-auto w-64 p-1.5 text-fg shadow-pop supports-[position-area:top]:m-0 supports-[position-area:top]:mb-1.5 supports-[position-area:top]:[inset:auto] supports-[position-area:top]:[position-area:top_span-right] supports-[position-area:top]:[position-try-fallbacks:flip-block]"
      >
        <p className="px-2.5 pt-1 pb-1.5 text-xs font-medium text-fg-muted">Your restaurants</p>
        <ul className="grid gap-0.5">
          {restaurants.map((r) => {
            const here = r.tenant_id === current;
            return (
              <li key={r.tenant_id}>
                <button
                  type="button"
                  disabled={here || pending}
                  aria-current={here ? "true" : undefined}
                  onClick={() => start(() => switchRestaurant(r.tenant_id))}
                  className="flex min-h-11 w-full cursor-pointer items-center gap-2.5 rounded-md px-2.5 text-left text-sm hover:bg-surface-sunken disabled:cursor-default aria-[current=true]:font-medium"
                >
                  <span className="min-w-0 flex-1">
                    <span className="block truncate">{r.restaurant}</span>
                    <span className="block text-xs text-fg-muted">{ROLE[r.role]}</span>
                  </span>
                  {here && <Check aria-label="Current" className="size-4 shrink-0" />}
                </button>
              </li>
            );
          })}
        </ul>
        <Link
          href="/signup"
          className="mt-1 flex min-h-11 items-center gap-2.5 rounded-md border-t border-line px-2.5 text-sm text-fg-muted hover:bg-surface-sunken hover:text-fg"
        >
          <Plus aria-hidden className="size-4" />
          Add a restaurant
        </Link>
      </div>
    </>
  );
}
