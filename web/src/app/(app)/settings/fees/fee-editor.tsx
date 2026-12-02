"use client";

import { useState, useTransition } from "react";
import { CircleAlert, Plus } from "lucide-react";

import { channelName, parseDollars } from "@/lib/format";
import type { SaveError } from "@/lib/inventory";

import { saveFee } from "./actions";

export type Fee = { channel: string; commission_bps: number; fixed_fee_cents: number; saved: boolean };

/** "27.5" -> 2750 basis points; null unless it is a percentage from 0 to 100. */
const toBps = (text: string) => {
  const n = Number(text.trim().replace("%", ""));
  return text.trim() !== "" && Number.isFinite(n) && n >= 0 && n <= 100 ? Math.round(n * 100) : null;
};

function Row({ fee }: { fee: Fee }) {
  const [pct, setPct] = useState(String(fee.commission_bps / 100));
  const [flat, setFlat] = useState((fee.fixed_fee_cents / 100).toFixed(2));
  const [saved, setSaved] = useState({ bps: fee.commission_bps, cents: fee.fixed_fee_cents, known: fee.saved });
  const [error, setError] = useState<SaveError | null>(null);
  const [pending, startTransition] = useTransition();

  const bps = toBps(pct);
  const cents = parseDollars(flat === "" ? "0" : flat);
  const valid = bps !== null && cents !== null;
  const dirty = valid && (bps !== saved.bps || cents !== saved.cents || !saved.known);

  function save(e: React.FormEvent) {
    e.preventDefault();
    if (!valid) return;
    startTransition(async () => {
      const failed = await saveFee(fee.channel, bps, cents);
      if (failed) return setError(failed);
      setError(null);
      setSaved({ bps, cents, known: true });
    });
  }

  return (
    <li className="p-5">
      <form onSubmit={save} className="grid grid-cols-2 gap-3 sm:grid-cols-[minmax(8rem,1fr)_8rem_8rem_auto] sm:items-end" aria-label={`${channelName(fee.channel)} fees`}>
        <div className="col-span-2 sm:col-span-1">
          <p className="font-medium">{channelName(fee.channel)}</p>
          <p className="text-sm text-fg-muted" role="status">
            {saved.known ? (dirty ? "Unsaved changes" : "Saved") : "Not set: counts as no fee"}
          </p>
        </div>
        <label className="grid gap-1.5 text-sm font-medium">
          Commission
          <span className="flex items-center gap-2">
            <input
              inputMode="decimal"
              className="field w-full min-w-0 tabular-nums"
              value={pct}
              aria-invalid={bps === null}
              onChange={(e) => setPct(e.target.value)}
            />
            <span aria-hidden className="text-fg-muted">
              %
            </span>
          </span>
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          Fee per order
          <span className="flex items-center gap-2">
            <span aria-hidden className="text-fg-muted">
              $
            </span>
            <input
              inputMode="decimal"
              className="field w-full min-w-0 tabular-nums"
              value={flat}
              aria-invalid={cents === null}
              onChange={(e) => setFlat(e.target.value)}
            />
          </span>
        </label>
        <button type="submit" disabled={pending || !dirty} className="btn-primary col-span-2 sm:col-span-1">
          {pending ? "Saving…" : "Save"}
        </button>
      </form>
      {!valid && <p className="pt-2 text-sm text-danger">Commission is a percentage from 0 to 100, and the fee is dollars and cents, like 0.50.</p>}
      {error && (
        <p role="alert" className="mt-3 flex gap-2 rounded-md bg-danger-bg p-3 text-danger">
          <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0" />
          {error.message}
        </p>
      )}
    </li>
  );
}

/** One row per sales channel. Channels already seen in your sales are listed; add any other by name. */
export function FeeEditor({ fees }: { fees: Fee[] }) {
  const [extra, setExtra] = useState<string[]>([]);
  const [name, setName] = useState("");
  const rows = [...fees, ...extra.filter((c) => !fees.some((f) => f.channel === c)).map((c) => ({ channel: c, commission_bps: 0, fixed_fee_cents: 0, saved: false }))];
  const channel = name.trim().toLowerCase().replace(/\s+/g, "_");
  const taken = rows.some((r) => r.channel === channel);

  return (
    <div className="grid gap-4">
      <ul className="panel divide-y divide-line">
        {rows.map((fee) => (
          <Row key={fee.channel} fee={fee} />
        ))}
      </ul>
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (!channel || taken) return;
          setExtra((all) => [...all, channel]);
          setName("");
        }}
      >
        <label className="grid gap-1.5 text-sm font-medium">
          Another channel
          <input className="field" placeholder="Grubhub" value={name} maxLength={40} autoComplete="off" onChange={(e) => setName(e.target.value)} />
        </label>
        <button type="submit" disabled={!channel || taken} className="btn-secondary">
          <Plus aria-hidden className="size-4" />
          Add channel
        </button>
      </form>
    </div>
  );
}
