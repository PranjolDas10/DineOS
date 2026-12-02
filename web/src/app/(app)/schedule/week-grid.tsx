"use client";

import { useOptimistic, useState, useTransition } from "react";
import { CircleAlert, Plus } from "lucide-react";

import { toast } from "@/components/toast";
import type { Schemas } from "@/lib/api";
import { moneyWhole } from "@/lib/format";
import { dayLabel, zoned } from "@/lib/time";

import { createShift, deleteShift, moveShift } from "./actions";
import { ShiftEditor, type Change, type Editing } from "./shift-editor";

type Shift = Schemas["ShiftOut"];
type Staff = Schemas["StaffOut"];

const hours = (s: Shift) => (Date.parse(s.ends_at) - Date.parse(s.starts_at)) / 3_600_000;
const cost = (s: Shift) => Math.round(hours(s) * s.hourly_rate_cents);

/** Staff x day. A shift belongs to the local day it starts on (a 17:00-01:00 close is Friday's). */
export function WeekGrid({
  days,
  tz,
  staff,
  shifts,
  laborByDay,
}: {
  days: string[];
  tz: string;
  staff: Staff[];
  shifts: Shift[];
  laborByDay: Record<string, number>;
}) {
  const [editing, setEditing] = useState<Editing | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [, startTransition] = useTransition();
  // The grid shows a save as done the moment the dialog closes; if the server refuses it, the
  // shift snaps back when the transition ends and the reason shows above the grid.
  // `saving` shifts can't be opened until the server answers: they have no id or version yet.
  const [shown, apply] = useOptimistic<(Shift & { saving?: true })[], Change>(shifts, (current, change) => {
    if (change.kind === "delete") return current.filter((s) => s.id !== change.shift.id);
    if (change.kind === "move") return current.map((s) => (s.id === change.shift.id ? { ...s, ...change.times, saving: true } : s));
    const draft = { id: `draft-${change.times.starts_at}`, staff_id: change.staff.id, hourly_rate_cents: change.staff.hourly_rate_cents, version: 0, ...change.times, saving: true as const };
    return [...current, draft];
  });

  function save(change: Change) {
    setFailure(null);
    startTransition(async () => {
      apply(change);
      const message =
        change.kind === "delete"
          ? await deleteShift(change.shift.id, change.shift.version)
          : change.kind === "move"
            ? await moveShift(change.shift.id, change.shift.version, change.times)
            : await createShift(change.staff.id, change.times);
      if (!message) return toast(change.kind === "delete" ? "Shift deleted" : change.kind === "move" ? "Shift saved" : "Shift added");
      setFailure(`${change.kind === "delete" ? "Didn't delete" : "Didn't save"} ${change.staff.name}'s shift: ${message}`);
    });
  }

  const cell = (staffId: string, day: string) =>
    shown
      .filter((s) => s.staff_id === staffId && zoned(s.starts_at, tz).day === day)
      .sort((a, b) => a.starts_at.localeCompare(b.starts_at));

  return (
    <>
      {failure && (
        <p role="alert" className="flex gap-2 rounded-md bg-danger-bg p-3 text-danger">
          <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0" />
          {failure}
        </p>
      )}
      <div className="panel overflow-x-auto">
        <table className="w-full min-w-[56rem] table-fixed border-collapse text-sm">
          <thead>
            <tr className="bg-bg text-left text-fg-muted">
              <th scope="col" className="w-36 px-3 py-2 font-medium">
                Staff
              </th>
              {days.map((d) => (
                <th key={d} scope="col" className="border-l border-line px-2 py-2 font-medium">
                  {dayLabel(d)}
                </th>
              ))}
              <th scope="col" className="border-l border-line px-3 py-2 text-right font-medium">
                Week
              </th>
            </tr>
          </thead>
          <tbody>
            {staff.map((person) => {
              const theirs = shown.filter((s) => s.staff_id === person.id);
              return (
                <tr key={person.id} className="border-t border-line align-top">
                  <th scope="row" className="px-3 py-3 text-left font-medium">
                    {person.name}
                    <span className="block font-normal text-fg-muted">{moneyWhole(person.hourly_rate_cents)}/h</span>
                  </th>
                  {days.map((d) => (
                    <td key={d} className="border-l border-line p-1.5">
                      <div className="grid gap-1.5">
                        {cell(person.id, d).map((s) => (
                          <button
                            key={s.id}
                            type="button"
                            disabled={s.saving}
                            aria-busy={s.saving}
                            onClick={() => setEditing({ staff: person, day: d, shift: s })}
                            className="cursor-pointer rounded-md border border-line bg-bg px-2 py-1.5 text-left transition-colors hover:border-fg-muted disabled:cursor-progress disabled:border-dashed"
                          >
                            <span className="block font-medium whitespace-nowrap">
                              {zoned(s.starts_at, tz).time}–{zoned(s.ends_at, tz).time}
                            </span>
                            {s.role && <span className="block truncate font-medium text-fg-muted capitalize">{s.role}</span>}
                            <span className="block text-fg-muted">
                              {hours(s).toFixed(1)} h, {moneyWhole(cost(s))}
                            </span>
                            {s.note && <span className="block truncate text-fg-muted">{s.note}</span>}
                          </button>
                        ))}
                        <button
                          type="button"
                          onClick={() => setEditing({ staff: person, day: d, shift: null })}
                          aria-label={`Add a shift for ${person.name} on ${dayLabel(d)}`}
                          className="grid min-h-8 cursor-pointer place-items-center rounded-sm text-fg-muted hover:bg-surface-sunken hover:text-fg"
                        >
                          <Plus aria-hidden className="size-4" />
                        </button>
                      </div>
                    </td>
                  ))}
                  <td className="border-l border-line px-3 py-3 text-right">
                    <span className="block font-semibold">{theirs.reduce((h, s) => h + hours(s), 0).toFixed(1)} h</span>
                    <span className="block text-fg-muted">{moneyWhole(theirs.reduce((c, s) => c + cost(s), 0))}</span>
                  </td>
                </tr>
              );
            })}
          </tbody>
          <tfoot>
            <tr className="border-t border-line-strong bg-bg">
              <th scope="row" className="px-3 py-2 text-left font-medium">
                Labor per day
              </th>
              {days.map((d) => (
                <td key={d} className="border-l border-line px-2 py-2 font-semibold">
                  {moneyWhole(laborByDay[d] ?? 0)}
                </td>
              ))}
              <td className="border-l border-line px-3 py-2 text-right font-semibold">
                {moneyWhole(Object.values(laborByDay).reduce((a, b) => a + b, 0))}
              </td>
            </tr>
          </tfoot>
        </table>
      </div>
      {editing && (
        <ShiftEditor
          key={editing.shift?.id ?? `${editing.staff.id}${editing.day}`}
          editing={editing}
          tz={tz}
          shifts={shifts}
          onSave={save}
          onClose={() => setEditing(null)}
        />
      )}
    </>
  );
}
