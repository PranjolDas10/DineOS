import Link from "@/components/link";
import { Check, Circle } from "lucide-react";

import type { Schemas } from "@/lib/api";
import { channelName } from "@/lib/format";

import { DismissButton } from "./first-run-dismiss";

type Progress = Schemas["Onboarding"];

// The recommended order: value first (sales), setup second. Each step links to where it is done.
const STEPS: Record<Progress["steps"][number]["key"], { title: string; text: string; href: string }> = {
  basics: {
    title: "Check your restaurant's basics",
    text: "Name, time zone and currency. Days and shifts follow the time zone.",
    href: "/settings/restaurant",
  },
  sales: {
    title: "Bring in your sales",
    text: "Upload a sales export, or connect a delivery app. Set what each app charges.",
    href: "/orders",
  },
  menu: { title: "Add the dishes you sell", text: "One tap per dish that sold but isn't on your menu.", href: "/orders" },
  costed: {
    title: "Cost your top dishes",
    text: "Recipes for the dishes that make most of your sales. The rest can wait.",
    href: "/menu",
  },
  receipts: {
    title: "Scan a supplier invoice",
    text: "Prices come from your invoices, so dish costs stay current.",
    href: "/get-app",
  },
  team: { title: "Invite your team", text: "Managers and staff, each with their own login and the phone app.", href: "/settings/team" },
  count: { title: "Do a first stock count", text: "Then set par levels, so low stock is flagged.", href: "/stock" },
};

/** A new restaurant's checklist, derived from its data: steps tick themselves as things happen. */
export function FirstRun({ progress }: { progress: Progress }) {
  const next = progress.steps.find((s) => !s.done)?.key;
  return (
    <section aria-labelledby="first-run-heading" className="panel grid gap-4 p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="first-run-heading" className="text-xl font-semibold">
            Set up your restaurant
          </h2>
          <p className="text-fg-muted tabular-nums">
            {progress.done} of {progress.steps.length} done. Do them in any order; this is the quickest path to real numbers.
          </p>
        </div>
        <DismissButton />
      </div>
      <ol className="grid gap-1">
        {progress.steps.map(({ key, done }) => {
          const step = STEPS[key];
          const href = key === "sales" && progress.channels_missing_fee.length > 0 ? "/settings/fees" : step.href;
          return (
            <li key={key}>
              <Link
                href={href}
                aria-current={key === next ? "step" : undefined}
                className="flex min-h-11 gap-3 rounded-md px-2 py-2 transition-colors hover:bg-surface-sunken aria-[current=step]:bg-surface-sunken"
              >
                {done ? (
                  <Check aria-hidden className="mt-0.5 size-4 shrink-0" />
                ) : (
                  <Circle aria-hidden className="mt-0.5 size-4 shrink-0 text-fg-muted" />
                )}
                <span>
                  <span className={`block font-medium ${done ? "text-fg-muted line-through" : ""}`}>
                    {step.title}
                    <span className="sr-only">{done ? " (done)" : " (to do)"}</span>
                  </span>
                  {!done && <span className="block text-sm text-fg-muted">{stepDetail(key, progress) ?? step.text}</span>}
                </span>
              </Link>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

function stepDetail(key: string, p: Progress): string | null {
  if (key === "sales" && p.channels_missing_fee.length > 0) {
    return `Set the fee for ${p.channels_missing_fee.map(channelName).join(", ")}: until then its commission counts as 0%.`;
  }
  if (key === "menu" && p.unmatched_items > 0) {
    return `${p.unmatched_items} sold ${p.unmatched_items === 1 ? "item isn't" : "items aren't"} on your menu yet.`;
  }
  if (key === "costed" && p.costed_share !== null) {
    return `${Math.round(p.costed_share * 100)}% of the last four weeks' sales have a recipe cost. Aim for 80%.`;
  }
  return null;
}
