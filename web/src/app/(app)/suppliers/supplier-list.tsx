"use client";

import { useState, useTransition } from "react";
import { Archive, ArchiveRestore, Mail, Pencil, Phone, Plus, Truck } from "lucide-react";

import type { Schemas } from "@/lib/api";

import { updateSupplier } from "./actions";
import { SupplierEditor } from "./supplier-editor";

type Supplier = Schemas["SupplierOut"];

/** Suppliers with who to call, and an editor dialog. Archived ones sit below and can be restored. */
export function SupplierList({ suppliers, counts }: { suppliers: Supplier[]; counts: Record<string, number> }) {
  const [editing, setEditing] = useState<Supplier | "new" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();
  const live = suppliers.filter((s) => !s.archived_at);
  const archived = suppliers.filter((s) => s.archived_at);

  function restore(s: Supplier) {
    startTransition(async () => setError((await updateSupplier(s.id, s.version, { archived: false }))?.message ?? null));
  }

  return (
    <section aria-labelledby="suppliers-title" className="panel overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-line px-5 py-4">
        <h2 id="suppliers-title" className="font-semibold">
          {live.length} {live.length === 1 ? "supplier" : "suppliers"}
        </h2>
        <button type="button" onClick={() => setEditing("new")} className="btn-primary min-h-9 text-sm">
          <Plus aria-hidden className="size-4" />
          New supplier
        </button>
      </div>
      {error && (
        <p role="alert" className="border-b border-line bg-danger-bg px-5 py-3 text-danger">
          {error}
        </p>
      )}
      {live.length === 0 ? (
        <div className="grid justify-items-center gap-2 p-10 text-center">
          <Truck aria-hidden className="size-6 text-fg-muted" />
          <h3 className="font-semibold">{archived.length ? "Every supplier is archived" : "No suppliers yet"}</h3>
          <p className="max-w-[45ch] text-fg-muted">
            {archived.length ? "Restore one below or add a new one." : "Add the first one. Checked receipts name their suppliers too."}
          </p>
        </div>
      ) : (
        <ul className="divide-y divide-line">
          {live.map((s) => (
            <li key={s.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-5 py-3">
              <div className="min-w-0 flex-1">
                <p className="font-medium">{s.name}</p>
                <p className="text-sm text-fg-muted">
                  {s.contact_name ?? "No contact name"}
                  {" · "}
                  {counts[s.id] ?? 0} {(counts[s.id] ?? 0) === 1 ? "ingredient" : "ingredients"}
                </p>
                <p className="flex flex-wrap gap-x-4 text-sm tabular-nums">
                  {s.phone && (
                    <a href={`tel:${s.phone}`} className="link inline-flex min-h-8 items-center gap-1.5">
                      <Phone aria-hidden className="size-3.5" />
                      {s.phone}
                    </a>
                  )}
                  {s.email && (
                    <a href={`mailto:${s.email}`} className="link inline-flex min-h-8 items-center gap-1.5">
                      <Mail aria-hidden className="size-3.5" />
                      {s.email}
                    </a>
                  )}
                </p>
              </div>
              <button type="button" onClick={() => setEditing(s)} className="btn-secondary min-h-9 text-sm">
                <Pencil aria-hidden className="size-4" />
                Edit<span className="sr-only"> {s.name}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {archived.length > 0 && (
        <div className="border-t border-line">
          <h3 className="px-5 pt-4 text-sm font-medium text-fg-muted">Archived</h3>
          <ul className="divide-y divide-line">
            {archived.map((s) => (
              <li key={s.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-5 py-3">
                <p className="min-w-0 flex-1 text-fg-muted">
                  <Archive aria-hidden className="mr-2 inline size-4 align-text-bottom" />
                  {s.name}
                </p>
                <button type="button" disabled={pending} onClick={() => restore(s)} className="btn-secondary min-h-9 text-sm">
                  <ArchiveRestore aria-hidden className="size-4" />
                  Restore<span className="sr-only"> {s.name}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {editing && <SupplierEditor key={editing === "new" ? "new" : editing.id} supplier={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </section>
  );
}
