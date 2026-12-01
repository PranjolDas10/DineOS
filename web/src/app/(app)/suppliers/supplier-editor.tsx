"use client";

import { useEffect, useRef, useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { CircleAlert } from "lucide-react";

import type { Schemas } from "@/lib/api";
import type { SaveError } from "@/lib/inventory";

import { createSupplier, updateSupplier } from "./actions";

type Supplier = Schemas["SupplierOut"];

/** Create or edit one supplier. On a 412 (someone saved first) Reload closes this stale copy
 * and refetches the list; reopening Edit shows the fresh row. */
export function SupplierEditor({ supplier, onClose }: { supplier: Supplier | null; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const router = useRouter();
  useEffect(() => dialog.current?.showModal(), []);

  const [name, setName] = useState(supplier?.name ?? "");
  const [contact, setContact] = useState(supplier?.contact_name ?? "");
  const [phone, setPhone] = useState(supplier?.phone ?? "");
  const [email, setEmail] = useState(supplier?.email ?? "");
  const [error, setError] = useState<SaveError | null>(null);
  const [confirmArchive, setConfirmArchive] = useState(false);
  const [pending, startTransition] = useTransition();

  function run(action: () => Promise<SaveError | null>) {
    startTransition(async () => {
      const failed = await action();
      if (failed) setError(failed);
      else dialog.current?.close();
    });
  }
  function save(e: React.FormEvent) {
    e.preventDefault();
    const fields = { name: name.trim(), phone: phone.trim() || null, contact_name: contact.trim() || null, email: email.trim() || null };
    run(() => (supplier ? updateSupplier(supplier.id, supplier.version, fields) : createSupplier(fields)));
  }

  return (
    <dialog
      ref={dialog}
      onClose={onClose}
      aria-labelledby="supplier-title"
      className="m-auto max-h-[calc(100dvh-2rem)] w-[min(30rem,calc(100vw-2rem))] rounded-lg border border-line bg-surface p-0 text-fg shadow-pop"
    >
      <form onSubmit={save} className="grid gap-5 p-6">
        <h2 id="supplier-title" className="text-xl font-semibold">
          {supplier ? "Edit supplier" : "New supplier"}
        </h2>
        <label className="grid gap-1.5 text-sm font-medium">
          Name
          <input required className="field" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          Contact name <span className="text-sm font-normal text-fg-muted">Optional, who to ask for</span>
          <input className="field" value={contact} maxLength={200} autoComplete="off" onChange={(e) => setContact(e.target.value)} />
        </label>
        <div className="grid gap-4 sm:grid-cols-2">
          <label className="grid gap-1.5 text-sm font-medium">
            Phone
            <input type="tel" className="field min-w-0" value={phone} maxLength={50} autoComplete="off" onChange={(e) => setPhone(e.target.value)} />
          </label>
          <label className="grid gap-1.5 text-sm font-medium">
            Email
            <input type="email" className="field min-w-0" value={email} maxLength={200} autoComplete="off" onChange={(e) => setEmail(e.target.value)} />
          </label>
        </div>
        {error && (
          <div role="alert" className="grid gap-2 rounded-md bg-danger-bg p-3 text-danger">
            <p className="flex gap-2">
              <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0" />
              {error.message}
            </p>
            {error.conflict && (
              <button
                type="button"
                onClick={() => {
                  dialog.current?.close();
                  router.refresh();
                }}
                className="btn-secondary justify-self-start"
              >
                Reload
              </button>
            )}
          </div>
        )}
        <div className="flex flex-wrap items-center gap-3">
          {supplier && (
            <button
              type="button"
              disabled={pending}
              onClick={() => (confirmArchive ? run(() => updateSupplier(supplier.id, supplier.version, { archived: true })) : setConfirmArchive(true))}
              className="min-h-10 cursor-pointer rounded-md px-3 font-medium text-danger transition-colors hover:bg-danger-bg"
            >
              {confirmArchive ? "Yes, archive it" : "Archive"}
            </button>
          )}
          <span className="flex-1" />
          <button type="button" onClick={() => dialog.current?.close()} className="btn-secondary">
            Cancel
          </button>
          <button type="submit" disabled={pending || !name.trim()} className="btn-primary">
            {pending ? "Saving…" : "Save supplier"}
          </button>
        </div>
        {confirmArchive && <p className="-mt-3 text-sm text-fg-muted">Archived suppliers leave this list. Their ingredients and past prices stay, and you can restore it later.</p>}
      </form>
    </dialog>
  );
}
