"use client";

import { useEffect, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import { BookOpen, Bell, Ellipsis, LogOut, CalendarDays, ChartNoAxesColumn, CookingPot, Inbox, KeyRound, ListChecks, Smartphone, Building2, Package, Percent, Plug, ReceiptText, Salad, Store, Truck, UserRound, Users, type LucideIcon } from "lucide-react";

import Link from "@/components/link";

export type Role = "owner" | "manager" | "staff";
// `staff: true` = staff can use it too. Everything else shows money or settings (owners and
// managers only); the API refuses those to staff anyway, this just keeps dead links out of view.
export type Destination = { href: string; label: string; icon: LucideIcon; hint: string; staff?: true };

// One list feeds the sidebar, the phone's More sheet and the command menu, so they can't drift apart.
const GROUPS: { title: string; links: Destination[] }[] = [
  {
    title: "Insights",
    links: [
      { href: "/", label: "Profit", icon: ChartNoAxesColumn, hint: "Sales, costs and what is left" },
      { href: "/menu", label: "Menu costs", icon: CookingPot, hint: "Food cost of every dish, and add or edit dishes" },
      { href: "/recipes", label: "Recipes", icon: BookOpen, hint: "What goes into each dish, and shared sauces and bases" },
      { href: "/customers", label: "Customers", icon: UserRound, hint: "Regulars, repeat rate and what they order" },
    ],
  },
  {
    title: "Operations",
    links: [
      { href: "/alerts", label: "Alerts", icon: Bell, hint: "Price changes and overdue checklists", staff: true },
      { href: "/orders", label: "Orders", icon: Inbox, hint: "Every channel's orders, day by day" },
      { href: "/receipts", label: "Receipts", icon: ReceiptText, hint: "Review scanned supplier receipts" },
      { href: "/checklists", label: "Checklists", icon: ListChecks, hint: "Closing progress, history, photo proof and templates", staff: true },
      { href: "/stock", label: "Stock", icon: Package, hint: "On hand against par, counts and waste", staff: true },
      { href: "/purchase-orders", label: "Purchase orders", icon: Truck, hint: "What to order from each supplier, as a message" },
      { href: "/ingredients", label: "Ingredients", icon: Salad, hint: "Par levels, reorder points, storage areas and prices" },
      { href: "/suppliers", label: "Suppliers", icon: Store, hint: "Who you order from and who to call" },
      { href: "/schedule", label: "Schedule", icon: CalendarDays, hint: "Shifts and labor for the week" },
    ],
  },
  {
    title: "Settings",
    links: [
      { href: "/settings/restaurant", label: "Restaurant", icon: Building2, hint: "Name, time zone and currency" },
      { href: "/settings/team", label: "Team", icon: Users, hint: "Members, roles and invite links" },
      { href: "/settings/fees", label: "Channel fees", icon: Percent, hint: "What each delivery app takes from a sale" },
      { href: "/settings/integrations", label: "Integrations", icon: Plug, hint: "Uber Eats, DoorDash and pickup webhooks" },
      { href: "/get-app", label: "Phone app", icon: Smartphone, hint: "Get DineOS on your phone: checklists, counts and scans", staff: true },
      { href: "/settings/account", label: "Account", icon: KeyRound, hint: "Change your password, sign out everywhere", staff: true },
    ],
  },
];

/** The pages this role can use, in nav order. */
export function groupsFor(role: Role) {
  return GROUPS.map((g) => ({ ...g, links: g.links.filter((l) => role !== "staff" || l.staff) })).filter(
    (g) => g.links.length > 0,
  );
}

// The phone's bottom bar: the pages used on the floor, then More for everything else.
const TABS: Record<Role, string[]> = {
  owner: ["/", "/menu", "/orders", "/receipts"],
  manager: ["/", "/menu", "/orders", "/receipts"],
  staff: ["/checklists", "/stock"],
};

const isCurrent = (href: string, pathname: string) => (href === "/" ? pathname === "/" : pathname.startsWith(href));

function Count({ n }: { n?: number }) {
  if (!n) return null;
  return (
    <span className="ml-auto rounded-full bg-primary px-1.5 text-xs leading-5 font-semibold text-on-primary">
      {n >= 100 ? "99+" : n}
      <span className="sr-only"> new</span>
    </span>
  );
}

/** The sidebar at laptop width. `counts` puts a number beside a link, e.g. unread alerts. */
export function Nav({ role, counts = {} }: { role: Role; counts?: Record<string, number> }) {
  const pathname = usePathname();
  return (
    <div className="grid gap-5">
      {groupsFor(role).map((group) => (
        <div key={group.title}>
          <p className="mb-1 px-2.5 text-xs font-medium text-fg-muted">{group.title}</p>
          <ul className="grid gap-0.5">
            {group.links.map(({ href, label, icon: Icon }) => (
              <li key={href}>
                <Link
                  href={href}
                  aria-current={isCurrent(href, pathname) ? "page" : undefined}
                  className="flex min-h-9 items-center gap-2.5 rounded-md px-2.5 text-sm font-medium text-fg-muted transition-colors hover:bg-surface-sunken hover:text-fg active:bg-line aria-[current=page]:bg-surface-sunken aria-[current=page]:text-fg"
                >
                  <Icon aria-hidden className="size-4" />
                  {label}
                  <Count n={counts[href]} />
                </Link>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}

const TAB =
  "flex min-h-14 flex-1 cursor-pointer flex-col items-center justify-center gap-1 px-1 text-[0.6875rem] font-medium whitespace-nowrap text-fg-muted transition-colors active:text-fg aria-[current=page]:text-fg";

/** The phone's bottom bar, in thumb reach. More opens a sheet with every other page, the theme and
 * sign out, so no page is reachable only by search. */
export function TabBar({ role, logout, theme }: { role: Role; logout: () => Promise<void>; theme: React.ReactNode }) {
  const pathname = usePathname();
  const sheet = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const links = groupsFor(role).flatMap((g) => g.links);
  const tabs = TABS[role].flatMap((href) => links.filter((l) => l.href === href));
  const inMore = !tabs.some((t) => isCurrent(t.href, pathname));
  // A tapped link closes the sheet; so does any other navigation (Back) while it is open.
  useEffect(() => sheet.current?.close(), [pathname]);

  return (
    <nav aria-label="Main" className="fixed inset-x-0 bottom-0 z-20 border-t border-line bg-surface pb-[env(safe-area-inset-bottom)] lg:hidden">
      <ul className="flex">
        {tabs.map(({ href, label, icon: Icon }) => (
          <li key={href} className="flex min-w-0 flex-1">
            <Link href={href} aria-current={isCurrent(href, pathname) ? "page" : undefined} className={TAB}>
              <Icon aria-hidden className="size-5" />
              {label}
            </Link>
          </li>
        ))}
        <li className="flex min-w-0 flex-1">
          <button
            type="button"
            aria-haspopup="dialog"
            aria-expanded={open}
            onClick={() => sheet.current?.showModal()}
            className={`${TAB} ${inMore ? "text-fg" : ""}`}
          >
            <Ellipsis aria-hidden className="size-5" />
            More
          </button>
        </li>
      </ul>
      <dialog
        ref={sheet}
        aria-label="More"
        onToggle={(e) => setOpen(e.currentTarget.open)}
        onClick={(e) => e.target === e.currentTarget && e.currentTarget.close()}
        className="sheet mt-auto mb-0 max-h-[85dvh] w-full max-w-none rounded-t-xl border-t border-line bg-surface p-0 text-fg shadow-pop"
      >
        <div className="grid gap-4 px-4 pt-3 pb-[calc(1rem+env(safe-area-inset-bottom))]">
          <span aria-hidden className="mx-auto h-1 w-10 rounded-full bg-line-strong" />
          {groupsFor(role).map((group) => (
            <div key={group.title}>
              <p className="mb-1 px-2 text-xs font-medium text-fg-muted">{group.title}</p>
              <ul className="grid grid-cols-2 gap-1">
                {group.links.map(({ href, label, icon: Icon }) => (
                  <li key={href}>
                    <Link
                      href={href}
                      aria-current={isCurrent(href, pathname) ? "page" : undefined}
                      onClick={() => sheet.current?.close()}
                      className="flex min-h-12 items-center gap-3 rounded-md px-2 font-medium transition-colors active:bg-surface-sunken aria-[current=page]:bg-surface-sunken"
                    >
                      <Icon aria-hidden className="size-5 text-fg-muted" />
                      {label}
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          ))}
          <div className="flex items-center justify-between gap-3 border-t border-line pt-3">
            <form action={logout}>
              <button type="submit" className="flex min-h-12 cursor-pointer items-center gap-3 rounded-md px-2 font-medium text-fg-muted active:bg-surface-sunken">
                <LogOut aria-hidden className="size-5" />
                Sign out
              </button>
            </form>
            {theme}
          </div>
        </div>
      </dialog>
    </nav>
  );
}

/** Alerts on a phone: a bell in the top bar, one tap from anywhere. */
export function AlertsBell({ unread }: { unread: number }) {
  const pathname = usePathname();
  return (
    <Link
      href="/alerts"
      aria-current={pathname.startsWith("/alerts") ? "page" : undefined}
      className="relative -mx-2 grid size-11 place-items-center rounded-md text-fg-muted transition-colors hover:text-fg aria-[current=page]:text-fg lg:hidden"
    >
      <Bell aria-hidden className="size-5" />
      <span className="sr-only">Alerts{unread > 0 && `, ${unread >= 100 ? "99+" : unread} new`}</span>
      {unread > 0 && <span aria-hidden className="absolute top-1.5 right-1.5 size-2 rounded-full bg-danger ring-2 ring-bg" />}
    </Link>
  );
}
