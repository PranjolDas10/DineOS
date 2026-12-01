"use client";

import { useState, useTransition } from "react";
import { Archive, ArchiveRestore, Pencil, Plus } from "lucide-react";

import type { Schemas } from "@/lib/api";
import { daysLabel, dueLabel } from "@/lib/checklist";

import { updateTemplate } from "./actions";
import { TemplateEditor } from "./template-editor";

type Template = Schemas["TemplateOut"];

/** What gets checked, on which days, due when. Owners and managers only; the API enforces it. */
export function Templates({ templates, tz }: { templates: Template[]; tz: string }) {
  const [editing, setEditing] = useState<Template | "new" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();
  const live = templates.filter((t) => t.active);
  const archived = templates.filter((t) => !t.active);

  function restore(t: Template) {
    startTransition(async () => setError(await updateTemplate(t.id, t.version, { active: true })));
  }

  return (
    <section id="templates" aria-labelledby="templates-title" className="panel scroll-mt-6 overflow-hidden">
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-line px-5 py-4">
        <div>
          <h2 id="templates-title" className="font-semibold">
            Set up checklists
          </h2>
          <p className="text-sm text-fg-muted">Changes apply from the next run. Today&apos;s run keeps the items it started with.</p>
        </div>
        <button type="button" onClick={() => setEditing("new")} className="btn-primary min-h-9 text-sm">
          <Plus aria-hidden className="size-4" />
          New checklist
        </button>
      </div>
      {error && (
        <p role="alert" className="border-b border-line bg-danger-bg px-5 py-3 text-danger">
          {error}
        </p>
      )}
      {live.length === 0 ? (
        <p className="p-8 text-center text-fg-muted">No active checklists. Create one and it starts with the next run.</p>
      ) : (
        <ul className="divide-y divide-line">
          {live.map((t) => (
            <li key={t.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-5 py-3">
              <div className="min-w-0 flex-1">
                <p className="font-medium">{t.name}</p>
                <p className="text-sm text-fg-muted">
                  {daysLabel(t.days_of_week)}, due {dueLabel(t.due_minutes)}, {t.items.length} {t.items.length === 1 ? "item" : "items"}
                </p>
              </div>
              <button type="button" onClick={() => setEditing(t)} className="btn-secondary min-h-9 text-sm">
                <Pencil aria-hidden className="size-4" />
                Edit<span className="sr-only"> {t.name}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {archived.length > 0 && (
        <div className="border-t border-line">
          <h3 className="px-5 pt-4 text-sm font-medium text-fg-muted">Archived</h3>
          <ul className="divide-y divide-line">
            {archived.map((t) => (
              <li key={t.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-5 py-3">
                <p className="min-w-0 flex-1 text-fg-muted">
                  <Archive aria-hidden className="mr-2 inline size-4 align-text-bottom" />
                  {t.name}
                </p>
                <button type="button" disabled={pending} onClick={() => restore(t)} className="btn-secondary min-h-9 text-sm">
                  <ArchiveRestore aria-hidden className="size-4" />
                  Restore<span className="sr-only"> {t.name}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {editing && <TemplateEditor key={editing === "new" ? "new" : editing.id} template={editing === "new" ? null : editing} tz={tz} onClose={() => setEditing(null)} />}
    </section>
  );
}
