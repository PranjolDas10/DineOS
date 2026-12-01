import type { Metadata } from "next";
import Link from "next/link";
import { ArrowRight, ChevronRight, Circle, CircleCheck, CircleX, Clock, ListChecks } from "lucide-react";

import { api, me, must, type Schemas } from "@/lib/api";
import { runKind, type RunKind } from "@/lib/checklist";
import { dayLabel, zoned } from "@/lib/time";

import { AutoRefresh } from "./auto-refresh";
import { PhotoProof } from "./photo-proof";
import { Templates } from "./templates";

export const metadata: Metadata = { title: "Checklists" };

type Run = Schemas["RunOut"];

const PAGE = 15;
const one = (v: string | string[] | undefined) => (typeof v === "string" ? v : undefined);

// Icon and words on every status: color alone never says "late".
const KINDS: Record<RunKind, { label: string; icon: typeof Clock; className: string }> = {
  on_time: { label: "On time", icon: CircleCheck, className: "bg-ok-bg text-ok" },
  late: { label: "Late", icon: Clock, className: "bg-warn-bg text-warn" },
  missed: { label: "Missed", icon: CircleX, className: "bg-danger-bg text-danger" },
  open: { label: "Open", icon: Circle, className: "bg-surface-sunken text-fg-muted" },
};

// Owner at night and manager on the floor: is tonight's close on track, and how did the
// last ones go? Ticking items off happens on the phone; this page is the read side, plus the
// templates that decide what gets checked.
export default async function ChecklistsPage({ searchParams }: PageProps<"/checklists">) {
  const params = await searchParams;
  const { timezone: tz, role } = await me();
  const manager = role !== "staff";
  const client = await api();
  const [today, history, templates] = await Promise.all([
    client.GET("/v1/checklists/today").then(must),
    client.GET("/v1/checklists/runs", { params: { query: { limit: PAGE, cursor: one(params.h) } } }).then(must),
    manager ? client.GET("/v1/checklists/templates", { params: { query: { limit: 50 } } }).then(must) : undefined,
  ]);

  const now = new Date();
  const clock = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit", timeZone: tz });
  const clockDay = new Intl.DateTimeFormat("en-US", { weekday: "short", hour: "numeric", minute: "2-digit", timeZone: tz });
  // Today's runs are on top already; the log below is the days before.
  const past = history.items.filter((r) => r.business_date !== today.date);
  const open = today.runs.filter((r) => !r.completed_at).length;

  return (
    <div className="rise mx-auto grid max-w-6xl gap-6 [&>*]:min-w-0">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Checklists</h1>
          <p className="max-w-[65ch] text-fg-muted">
            {today.runs.length === 0
              ? "Closing checklists, who ticked what and when, with photo proof."
              : open === 0
                ? "Every checklist is finished today."
                : `${open} of ${today.runs.length} ${today.runs.length === 1 ? "checklist is" : "checklists are"} still open.`}{" "}
            People tick items off on the phone.
          </p>
        </div>
        <AutoRefresh />
      </div>

      <section aria-labelledby="today-title" className="grid gap-4">
        <h2 id="today-title" className="font-semibold">
          Today, {dayLabel(today.date)}
        </h2>
        {today.runs.length === 0 ? (
          <Empty title="Nothing to check today">
            {manager ? "No checklist runs on this day of the week. Add one below, or turn this day on." : "No checklist runs today. A manager sets which days each one runs."}
          </Empty>
        ) : (
          today.runs.map((r) => {
            const kind = runKind(r, now);
            return (
              <article key={r.id} aria-labelledby={`run-${r.id}`} className="panel overflow-hidden">
                <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-line px-5 py-4">
                  <div>
                    <h3 id={`run-${r.id}`} className="font-semibold">
                      {r.name}
                    </h3>
                    <p className="text-sm text-fg-muted">
                      Due {clock.format(new Date(r.due_at))}
                      {r.completed_at && `, finished ${clock.format(new Date(r.completed_at))}`}
                    </p>
                  </div>
                  <div className="flex items-center gap-3">
                    <p className="text-sm font-medium tabular-nums">
                      {r.done} of {r.total} done
                    </p>
                    <KindBadge kind={kind} label={kind === "missed" ? "Overdue" : undefined} />
                  </div>
                </div>
                <div aria-hidden className="h-1.5 bg-surface-sunken">
                  <div className={`h-full ${kind === "missed" ? "bg-danger" : kind === "late" ? "bg-warn" : "bg-ok"}`} style={{ width: `${(r.done / Math.max(r.total, 1)) * 100}%` }} />
                </div>
                <Items run={r} tz={tz} clock={clock} clockDay={clockDay} />
              </article>
            );
          })
        )}
      </section>

      <section id="history" aria-labelledby="history-title" className="panel scroll-mt-6 overflow-hidden">
        <div className="border-b border-line px-5 py-4">
          <h2 id="history-title" className="font-semibold">
            History
          </h2>
          <p className="text-sm text-fg-muted">Most recent first. Open a day to see who ticked each item.</p>
        </div>
        {past.length === 0 ? (
          <p className="p-8 text-center text-fg-muted">No earlier runs yet. Finished and missed checklists show up here.</p>
        ) : (
          <div>
            {past.map((r) => {
              const kind = runKind(r, now);
              return (
                <details key={r.id} className="group border-b border-line last:border-b-0">
                  <summary className="flex min-h-14 cursor-pointer list-none items-center gap-3 px-5 py-3 transition-colors hover:bg-surface-sunken [&::-webkit-details-marker]:hidden">
                    <ChevronRight aria-hidden className="size-4 shrink-0 text-fg-muted transition-transform group-open:rotate-90" />
                    <span className="w-28 shrink-0 font-medium">{dayLabel(r.business_date)}</span>
                    <span className="min-w-0 flex-1 truncate text-fg-muted">
                      <span className="max-sm:hidden">{r.name}, </span>
                      {r.done} of {r.total}
                    </span>
                    <span className="hidden text-sm whitespace-nowrap text-fg-muted sm:block">
                      {r.completed_at ? `Finished ${clock.format(new Date(r.completed_at))}` : `Due ${clock.format(new Date(r.due_at))}`}
                    </span>
                    <KindBadge kind={kind} />
                  </summary>
                  <Items run={r} tz={tz} clock={clock} clockDay={clockDay} />
                </details>
              );
            })}
          </div>
        )}
        {(history.next_cursor || params.h) && (
          <p className="flex gap-4 border-t border-line px-5 py-3 text-sm">
            {params.h && (
              <Link href="/checklists#history" className="font-medium text-accent-text">
                Newest
              </Link>
            )}
            {history.next_cursor && (
              <Link href={`/checklists?h=${history.next_cursor}#history`} className="inline-flex items-center gap-1 font-medium text-accent-text">
                Older
                <ArrowRight aria-hidden className="size-3.5" />
              </Link>
            )}
          </p>
        )}
      </section>

      {templates && <Templates templates={templates.items} tz={tz} />}
    </div>
  );
}

function Empty({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="panel grid justify-items-center gap-2 p-10 text-center">
      <ListChecks aria-hidden className="size-6 text-fg-muted" />
      <h3 className="font-semibold">{title}</h3>
      <p className="max-w-[45ch] text-fg-muted">{children}</p>
    </div>
  );
}

function KindBadge({ kind, label }: { kind: RunKind; label?: string }) {
  const k = KINDS[kind];
  return (
    <span className={`badge ${k.className}`}>
      <k.icon aria-hidden className="size-3.5" />
      {label ?? k.label}
    </span>
  );
}

/** One checklist's items: state, who ticked it and when, and the photo proof if there is one. */
function Items({ run, tz, clock, clockDay }: { run: Run; tz: string; clock: Intl.DateTimeFormat; clockDay: Intl.DateTimeFormat }) {
  return (
    <ul className="divide-y divide-line">
      {run.items.map((i) => {
        // An after-midnight tick gets its weekday so "12:10 AM" can't read as the evening before.
        const stamp = i.checked_at && (zoned(i.checked_at, tz).day === run.business_date ? clock : clockDay).format(new Date(i.checked_at));
        const who = `${i.checked_by ?? "Someone"} at ${stamp}`;
        return (
          <li key={i.id} className="flex items-center gap-3 px-5 py-3">
            {i.checked ? <CircleCheck aria-hidden className="size-5 shrink-0 text-ok" /> : <Circle aria-hidden className="size-5 shrink-0 text-fg-muted" />}
            <div className="min-w-0 flex-1">
              <p className={i.checked ? undefined : "text-fg-muted"}>
                {i.label}
                <span className="sr-only">{i.checked ? ", done" : ", not done"}</span>
              </p>
              {i.checked && <p className="text-sm text-fg-muted">{who}</p>}
            </div>
            {i.photo_url && <PhotoProof url={i.photo_url} item={i.label} caption={who} />}
          </li>
        );
      })}
    </ul>
  );
}
