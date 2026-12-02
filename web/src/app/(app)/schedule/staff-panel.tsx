"use client";

import { useState } from "react";
import { Pencil, Plus, Users } from "lucide-react";

import type { Schemas } from "@/lib/api";
import { money } from "@/lib/format";

import { StaffEditor } from "./staff-editor";

type Staff = Schemas["StaffOut"];
export type Member = { user_id: string; email: string };

/** Who can be scheduled, and what they are paid. Add, change a wage, or archive someone who left. */
export function StaffPanel({ staff, members }: { staff: Staff[]; members: Member[] }) {
  const [editing, setEditing] = useState<Staff | "new" | null>(null);
  const active = staff.filter((s) => s.active);
  const archived = staff.filter((s) => !s.active);

  return (
    <section aria-labelledby="staff-heading" className="panel overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-4">
        <h2 id="staff-heading" className="text-xl font-semibold">
          Staff
        </h2>
        <button type="button" onClick={() => setEditing("new")} className="btn-secondary min-h-9 text-sm">
          <Plus aria-hidden className="size-4" />
          Add staff
        </button>
      </div>
      {active.length === 0 ? (
        <div className="grid justify-items-center gap-3 p-10 text-center">
          <Users aria-hidden className="size-6 text-fg-muted" />
          <p className="max-w-[44ch] text-fg-muted">Add the people who work for you with their hourly wage. Then you can build the week and see labor cost.</p>
          <button type="button" onClick={() => setEditing("new")} className="btn-primary">
            Add your first person
          </button>
        </div>
      ) : (
        <ul className="divide-y divide-line">
          {active.map((s) => (
            <Row key={s.id} person={s} onEdit={() => setEditing(s)} />
          ))}
        </ul>
      )}
      {archived.length > 0 && (
        <details className="border-t border-line">
          <summary className="cursor-pointer px-5 py-3 text-sm font-medium text-fg-muted">Archived ({archived.length})</summary>
          <ul className="divide-y divide-line">
            {archived.map((s) => (
              <Row key={s.id} person={s} onEdit={() => setEditing(s)} />
            ))}
          </ul>
        </details>
      )}
      {editing && <StaffEditor key={editing === "new" ? "new" : editing.id} person={editing === "new" ? null : editing} members={members} taken={staff} onClose={() => setEditing(null)} />}
    </section>
  );
}

function Row({ person, onEdit }: { person: Staff; onEdit: () => void }) {
  return (
    <li className="flex items-center justify-between gap-3 px-5 py-2.5">
      <span className="min-w-0">
        <span className="block truncate font-medium">{person.name}</span>
        <span className="block text-sm text-fg-muted tabular-nums">{money(person.hourly_rate_cents)} an hour</span>
      </span>
      <button type="button" onClick={onEdit} className="btn-secondary min-h-9 text-sm" aria-label={`Edit ${person.name}`}>
        <Pencil aria-hidden className="size-4" />
        Edit
      </button>
    </li>
  );
}
