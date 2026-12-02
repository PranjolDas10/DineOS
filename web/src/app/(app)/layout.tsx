import { LogOut } from "lucide-react";

import { Mark } from "@/components/mark";
import { Toaster } from "@/components/toast";
import { api, me as whoAmI } from "@/lib/api";

import { logout } from "../actions";
import { CommandMenu } from "./command-menu";
import { AlertsBell, Nav, TabBar } from "./nav";
import { RestaurantSwitcher } from "./restaurant-switcher";
import { ThemeToggle } from "./theme-toggle";

// Sidebar at laptop width (owner at night). On a phone: a slim top bar and a bottom tab bar in
// thumb reach; its More sheet holds every other page, the theme and sign out. Pages sit on the gray
// canvas and put their content in white panels.
export default async function AppLayout({ children }: { children: React.ReactNode }) {
  const [me, unread] = await Promise.all([
    whoAmI(),
    // The badge is a nicety: if the count fails to load, show none instead of breaking every page.
    api()
      .then((client) => client.GET("/v1/alerts/unread-count"))
      .then((result) => result.data?.unread ?? 0),
  ]);
  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[15rem_minmax(0,1fr)]">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-10 focus:rounded-md focus:bg-surface focus:p-3"
      >
        Skip to content
      </a>
      <header className="sticky top-0 z-20 flex items-center gap-x-4 border-b border-line bg-bg px-4 py-2.5 lg:h-dvh lg:flex-col lg:items-stretch lg:gap-y-5 lg:border-r lg:border-b-0 lg:px-3 lg:py-4">
        <p className="flex items-center gap-2.5 px-1.5 font-semibold tracking-tight">
          <Mark /> DineOS
        </p>
        <div className="ml-auto w-32 lg:ml-0 lg:w-auto">
          <CommandMenu role={me.role} current={me.tenant_id} restaurants={me.memberships} />
        </div>
        <AlertsBell unread={unread} />
        <nav aria-label="Main" className="hidden lg:block lg:min-h-0 lg:overflow-y-auto">
          <Nav role={me.role} counts={{ "/alerts": unread }} />
        </nav>
        <div className="hidden lg:mt-auto lg:grid lg:grid-cols-[minmax(0,1fr)] lg:gap-3 lg:border-t lg:border-line lg:pt-3">
          <RestaurantSwitcher current={me.tenant_id} email={me.email} role={me.role} restaurants={me.memberships} />
          <div className="flex items-center gap-2 lg:justify-between">
            <form action={logout}>
              <button
                type="submit"
                className="flex min-h-9 cursor-pointer items-center gap-2.5 rounded-md px-2.5 text-sm font-medium text-fg-muted transition-colors hover:bg-surface-sunken hover:text-fg"
              >
                <LogOut aria-hidden className="size-4" />
                Sign out
              </button>
            </form>
            <ThemeToggle />
          </div>
        </div>
      </header>
      <TabBar role={me.role} logout={logout} theme={<ThemeToggle />} />
      <Toaster />
      <main id="main" className="min-w-0 px-4 pt-6 pb-24 sm:px-8 lg:px-10 lg:py-8">
        {children}
      </main>
    </div>
  );
}
