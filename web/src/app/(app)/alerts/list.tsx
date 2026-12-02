"use client";

import { useOptimistic, useState } from "react";
import { ArrowRight, Bell, CircleAlert, BellOff, CheckCheck, ClipboardList, Package, ScanLine, Tags, type LucideIcon } from "lucide-react";

import Link from "@/components/link";
import { toast } from "@/components/toast";
import type { Schemas } from "@/lib/api";

import { markAllRead } from "./actions";

// Where each kind of alert sends the owner, and its icon. Unknown kinds still list, without a link.
const KINDS: Record<string, { icon: LucideIcon; href?: string; action?: string }> = {
  price_change: { icon: Tags, href: "/menu", action: "See the dishes" },
  checklist_overdue: { icon: ClipboardList, href: "/checklists", action: "Open checklists" },
  low_stock: { icon: Package, href: "/stock", action: "See stock" },
  receipt_budget: { icon: ScanLine, href: "/receipts", action: "See receipts" },
};

const when = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

/** The list, so "Mark all read" can show everything read the moment it's pressed. */
export function AlertsList({ items: loaded }: { items: Schemas["AlertOut"][] }) {
  const [items, readAll] = useOptimistic(loaded, (current) => current.map((a) => ({ ...a, read_at: a.read_at ?? new Date().toISOString() })));
  const unread = items.filter((a) => a.read_at === null).length;
  const [failed, setFailed] = useState(false);

  return (
    <div className="mx-auto grid max-w-6xl gap-6 [&>*]:min-w-0 [&>*]:max-w-3xl">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Alerts</h1>
          <p className="text-fg-muted">
            {unread === 0 ? "Nothing new." : `${unread} new.`} Price changes from checked receipts and overdue
            checklists land here.
          </p>
        </div>
        {unread > 0 && (
          <form
            action={async () => {
              setFailed(false);
              readAll(null);
              const failed = (await markAllRead()) > 0;
              setFailed(failed);
              if (!failed) toast(unread === 1 ? "Alert marked read" : `${unread} alerts marked read`);
            }}
          >
            <button type="submit" className="btn-secondary min-h-9 text-sm">
              <CheckCheck aria-hidden className="size-4" />
              Mark all read
            </button>
          </form>
        )}
      </div>
      {failed && (
        <p role="alert" className="flex gap-2 rounded-md bg-danger-bg p-3 text-danger">
          <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0" />
          Some alerts are still unread: the server didn&apos;t take every change. Try again.
        </p>
      )}

      {items.length === 0 ? (
        <section className="panel grid justify-items-center gap-2 p-10 text-center">
          <BellOff aria-hidden className="size-6 text-fg-muted" />
          <h2 className="font-semibold">No alerts yet</h2>
          <p className="max-w-[45ch] text-fg-muted">
            When a checked receipt moves an ingredient price by 5% or more, it shows up here.
          </p>
        </section>
      ) : (
        <ul className="panel divide-y divide-line overflow-hidden">
          {items.map((a) => {
            const kind = KINDS[a.kind] ?? { icon: Bell };
            const isNew = a.read_at === null;
            return (
              <li key={a.id} className="flex gap-4 px-5 py-4">
                <span className={`mt-0.5 shrink-0 ${isNew ? "text-fg" : "text-fg-muted"}`}>
                  <kind.icon aria-hidden className="size-4" />
                </span>
                <div className="min-w-0 flex-1">
                  <p className="flex flex-wrap items-baseline gap-x-2">
                    <span className={isNew ? "font-semibold" : "font-medium text-fg-muted"}>{a.title}</span>
                    {isNew && (
                      <span className="inline-flex items-center gap-1.5 text-sm text-accent-text">
                        <span aria-hidden className="size-2 rounded-full bg-accent" />
                        New
                      </span>
                    )}
                  </p>
                  <p className="text-sm text-fg-muted">{a.body}</p>
                  <p className="mt-1 flex flex-wrap items-center gap-x-3 text-sm text-fg-muted">
                    <time dateTime={a.created_at}>{when.format(new Date(a.created_at))}</time>
                    {kind.href && (
                      <Link href={kind.href} className="inline-flex items-center gap-1 font-medium text-accent-text">
                        {kind.action}
                        <ArrowRight aria-hidden className="size-3.5" />
                      </Link>
                    )}
                  </p>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
