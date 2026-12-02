"use client";

import { useEffect, useRef, useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { CircleAlert } from "lucide-react";

import type { Schemas } from "@/lib/api";
import { parseDollars } from "@/lib/format";
import type { SaveError } from "@/lib/inventory";
import { uuidv7 } from "@/lib/uuid";

import { createStaff, updateStaff } from "./staff-actions";
import type { Member } from "./staff-panel";

type Staff = Schemas["StaffOut"];

/** Add or edit one person on the schedule: name and hourly wage. Archiving takes them off the
 * grid but keeps their past shifts and labor cost. On a 412 (someone saved first) Reload closes
 * this stale copy and refetches. */
export function StaffEditor({
  person,
  members,
  taken,
  onClose,
}: {
  person: Staff | null;
  members: Member[];
  taken: Staff[];
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const router = useRouter();
  useEffect(() => dialog.current?.showModal(), []);

  const [id] = useState(() => person?.id ?? uuidv7());
  const [name, setName] = useState(person?.name ?? "");
  const [rate, setRate] = useState(person ? (person.hourly_rate_cents / 100).toFixed(2) : "");
  const [userId, setUserId] = useState(person?.user_id ?? "");
  // One schedule row per member: hide members already linked to someone else.
  const linkable = members.filter((m) => m.user_id === person?.user_id || !taken.some((s) => s.user_id === m.user_id));
  const [error, setError] = useState<SaveError | null>(null);
  const [confirmArchive, setConfirmArchive] = useState(false);
  const [pending, startTransition] = useTransition();

  const cents = parseDollars(rate);
  const archived = person ? !person.active : false;

  function run(action: () => Promise<SaveError | null>) {
    startTransition(async () => {
      const failed = await action();
      if (failed) setError(failed);
      else dialog.current?.close();
    });
  }
  function save(e: React.FormEvent) {
    e.preventDefault();
    if (cents === null) return;
    const fields = { name: name.trim(), hourly_rate_cents: cents, user_id: userId || null };
    run(() => (person ? updateStaff(person.id, person.version, fields) : createStaff(id, fields)));
  }

  return (
    <dialog
      ref={dialog}
      onClose={onClose}
      aria-labelledby="staff-title"
      className="m-auto max-h-[calc(100dvh-2rem)] w-[min(28rem,calc(100vw-2rem))] rounded-lg border border-line bg-surface p-0 text-fg shadow-pop"
    >
      <form onSubmit={save} className="grid gap-5 p-6">
        <h2 id="staff-title" className="text-xl font-semibold">
          {person ? "Edit staff member" : "Add staff member"}
        </h2>
        <label className="grid gap-1.5 text-sm font-medium">
          Name
          <input required className="field" value={name} maxLength={200} autoComplete="off" onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          Hourly wage
          <input
            required
            inputMode="decimal"
            placeholder="$16.50"
            className="field tabular-nums"
            value={rate}
            aria-invalid={rate !== "" && cents === null}
            aria-describedby="rate-hint"
            onChange={(e) => setRate(e.target.value)}
          />
          <span id="rate-hint" className={`text-sm font-normal ${rate !== "" && cents === null ? "text-danger" : "text-fg-muted"}`}>
            {rate !== "" && cents === null
              ? "Enter dollars and cents, like 16.50."
              : person
                ? "Shifts already on the schedule keep the wage they were set with. New shifts use this one."
                : "What you pay per hour. It turns shifts into labor cost on Profit."}
          </span>
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          Signs in as
          <select className="field" value={userId} aria-describedby="link-hint" onChange={(e) => setUserId(e.target.value)}>
            <option value="">Nobody (not on the team yet)</option>
            {linkable.map((m) => (
              <option key={m.user_id} value={m.user_id}>
                {m.email}
              </option>
            ))}
          </select>
          <span id="link-hint" className="text-sm font-normal text-fg-muted">
            Links this person to their DineOS login, so the phone app can show them their own shifts.
          </span>
        </label>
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
          {person && (
            <button
              type="button"
              disabled={pending}
              onClick={() => (archived || confirmArchive ? run(() => updateStaff(person.id, person.version, { active: archived })) : setConfirmArchive(true))}
              className={`min-h-10 cursor-pointer rounded-md px-3 font-medium transition-colors ${archived ? "hover:bg-surface-sunken" : "text-danger hover:bg-danger-bg"}`}
            >
              {archived ? "Restore" : confirmArchive ? "Yes, archive" : "Archive"}
            </button>
          )}
          <span className="flex-1" />
          <button type="button" onClick={() => dialog.current?.close()} className="btn-secondary">
            Cancel
          </button>
          <button type="submit" disabled={pending || !name.trim() || cents === null} className="btn-primary">
            {pending ? "Saving…" : person ? "Save" : "Add"}
          </button>
        </div>
        {confirmArchive && !archived && <p className="-mt-3 text-sm text-fg-muted">They leave the grid. Past shifts and labor cost stay, and you can restore them later.</p>}
      </form>
    </dialog>
  );
}
