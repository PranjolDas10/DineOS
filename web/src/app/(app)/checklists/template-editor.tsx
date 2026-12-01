"use client";

import { useEffect, useRef, useState, useTransition } from "react";
import { ArrowDown, ArrowUp, CircleAlert, Plus, X } from "lucide-react";

import type { Schemas } from "@/lib/api";
import { joinDue, splitDue, WEEKDAYS } from "@/lib/checklist";

import { createTemplate, updateTemplate } from "./actions";

type Template = Schemas["TemplateOut"];
type Item = { id: string; label: string };

/** Create or edit one checklist: name, days, due time (restaurant time), items in order.
 * Existing items keep their ids, so a renamed item is still the same item in the history. */
export function TemplateEditor({ template, tz, onClose }: { template: Template | null; tz: string; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => dialog.current?.showModal(), []);

  const due = splitDue(template?.due_minutes ?? 23 * 60);
  const [name, setName] = useState(template?.name ?? "");
  const [days, setDays] = useState<number[]>(template?.days_of_week ?? [0, 1, 2, 3, 4, 5, 6]);
  const [time, setTime] = useState(due.time);
  const [nextDay, setNextDay] = useState(due.nextDay);
  const [items, setItems] = useState<Item[]>(template?.items.map((i) => ({ id: i.id ?? crypto.randomUUID(), label: i.label })) ?? []);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [confirmArchive, setConfirmArchive] = useState(false);
  const [pending, startTransition] = useTransition();
  const addInput = useRef<HTMLInputElement>(null);

  // A typed but not yet added item still counts when saving.
  const final = draft.trim() ? [...items, { id: crypto.randomUUID(), label: draft.trim() }] : items;
  const ready = name.trim() !== "" && days.length > 0 && final.some((i) => i.label.trim() !== "");

  function move(index: number, by: -1 | 1) {
    setItems((list) => {
      const next = [...list];
      [next[index], next[index + by]] = [next[index + by], next[index]];
      return next;
    });
  }
  function add() {
    if (!draft.trim()) return;
    setItems([...items, { id: crypto.randomUUID(), label: draft.trim() }]);
    setDraft("");
    addInput.current?.focus();
  }
  function run(action: () => Promise<string | null>) {
    startTransition(async () => {
      const message = await action();
      if (message) setError(message);
      else dialog.current?.close();
    });
  }
  function save(e: React.FormEvent) {
    e.preventDefault();
    const fields = {
      name: name.trim(),
      days_of_week: [...days].sort(),
      due_minutes: joinDue(time, nextDay),
      items: final.map((i) => ({ ...i, label: i.label.trim() })).filter((i) => i.label),
    };
    run(() => (template ? updateTemplate(template.id, template.version, fields) : createTemplate(fields)));
  }

  return (
    <dialog
      ref={dialog}
      onClose={onClose}
      aria-labelledby="template-title"
      className="m-auto max-h-[calc(100dvh-2rem)] w-[min(36rem,calc(100vw-2rem))] rounded-lg border border-line bg-surface p-0 text-fg shadow-pop"
    >
      <form onSubmit={save} className="grid gap-5 p-6">
        <div>
          <h2 id="template-title" className="text-xl font-semibold">
            {template ? "Edit checklist" : "New checklist"}
          </h2>
          <p className="text-fg-muted">Changes apply from the next run.</p>
        </div>

        <label className="grid gap-1.5 text-sm font-medium">
          Name
          <input required className="field" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
        </label>

        <fieldset className="grid gap-1.5">
          <legend className="mb-1.5 text-sm font-medium">Runs on</legend>
          <div className="flex flex-wrap gap-2">
            {WEEKDAYS.map((label, i) => (
              <label
                key={label}
                className="flex min-h-10 min-w-12 cursor-pointer items-center justify-center rounded-md border border-line px-3 text-sm font-medium has-[:checked]:border-fg has-[:checked]:bg-surface-sunken has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2"
              >
                <input
                  type="checkbox"
                  className="sr-only"
                  checked={days.includes(i)}
                  onChange={(e) => setDays(e.target.checked ? [...days, i] : days.filter((d) => d !== i))}
                />
                {label}
              </label>
            ))}
          </div>
        </fieldset>

        <div className="grid gap-1.5">
          <div className="flex flex-wrap items-end gap-x-4 gap-y-2">
            <label className="grid gap-1.5 text-sm font-medium">
              Due at
              <input type="time" required className="field min-w-0" value={time} onChange={(e) => setTime(e.target.value)} aria-describedby="due-hint" />
            </label>
            <label className="flex min-h-11 items-center gap-2 text-sm">
              <input type="checkbox" className="size-4" checked={nextDay} onChange={(e) => setNextDay(e.target.checked)} />
              The next day, after midnight
            </label>
          </div>
          <p id="due-hint" className="text-sm text-fg-muted">
            Restaurant time ({tz}). If it is not finished by then, the owner gets an alert.
          </p>
        </div>

        <fieldset className="grid gap-2">
          <legend className="mb-1 text-sm font-medium">Items, in the order they are checked</legend>
          {items.length === 0 && <p className="text-sm text-fg-muted">No items yet. Add the first one below.</p>}
          <ol className="grid gap-2">
            {items.map((item, i) => (
              <li key={item.id} className="flex items-center gap-1.5">
                <input
                  aria-label={`Item ${i + 1}`}
                  className="field min-w-0 flex-1"
                  value={item.label}
                  maxLength={200}
                  onChange={(e) => setItems(items.map((x) => (x.id === item.id ? { ...x, label: e.target.value } : x)))}
                />
                <IconButton label={`Move "${item.label}" up`} disabled={i === 0} onClick={() => move(i, -1)}>
                  <ArrowUp aria-hidden className="size-4" />
                </IconButton>
                <IconButton label={`Move "${item.label}" down`} disabled={i === items.length - 1} onClick={() => move(i, 1)}>
                  <ArrowDown aria-hidden className="size-4" />
                </IconButton>
                <IconButton label={`Remove "${item.label}"`} onClick={() => setItems(items.filter((x) => x.id !== item.id))}>
                  <X aria-hidden className="size-4" />
                </IconButton>
              </li>
            ))}
          </ol>
          <div className="flex gap-2">
            <input
              ref={addInput}
              aria-label="New item"
              placeholder="Add an item, e.g. Fryer off"
              className="field min-w-0 flex-1"
              value={draft}
              maxLength={200}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault(); // Enter adds the item; it does not save the dialog
                  add();
                }
              }}
            />
            <button type="button" onClick={add} disabled={!draft.trim()} className="btn-secondary">
              <Plus aria-hidden className="size-4" />
              Add
            </button>
          </div>
        </fieldset>

        {error && (
          <p role="alert" className="flex gap-2 rounded-md bg-danger-bg p-3 text-danger">
            <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0" />
            {error}
          </p>
        )}
        <div className="flex flex-wrap items-center gap-3">
          {template && (
            <button
              type="button"
              disabled={pending}
              onClick={() => (confirmArchive ? run(() => updateTemplate(template.id, template.version, { active: false })) : setConfirmArchive(true))}
              className="min-h-10 cursor-pointer rounded-md px-3 font-medium text-danger transition-colors hover:bg-danger-bg"
            >
              {confirmArchive ? "Yes, archive it" : "Archive"}
            </button>
          )}
          <span className="flex-1" />
          <button type="button" onClick={() => dialog.current?.close()} className="btn-secondary">
            Cancel
          </button>
          <button type="submit" disabled={pending || !ready} className="btn-primary">
            {pending ? "Saving…" : "Save checklist"}
          </button>
        </div>
        {confirmArchive && (
          <p className="-mt-3 text-sm text-fg-muted">Archived checklists stop creating runs. Past runs stay in the history, and you can restore it later.</p>
        )}
      </form>
    </dialog>
  );
}

function IconButton({ label, disabled, onClick, children }: { label: string; disabled?: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      aria-label={label}
      disabled={disabled}
      onClick={onClick}
      className="grid size-10 shrink-0 cursor-pointer place-items-center rounded-md text-fg-muted transition-colors hover:bg-surface-sunken hover:text-fg disabled:cursor-default disabled:opacity-40"
    >
      {children}
    </button>
  );
}
