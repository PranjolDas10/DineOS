"use client";

import { useActionState } from "react";
import { useRouter } from "next/navigation";
import { Check, CircleAlert } from "lucide-react";

import type { Schemas } from "@/lib/api";

import { saveRestaurant, type RestaurantResult } from "./actions";

const CURRENCIES = ["USD", "CAD", "GBP", "EUR", "AUD", "INR"];
const ZONES = Intl.supportedValuesOf("timeZone");

export function RestaurantForm({ restaurant, canEdit }: { restaurant: Schemas["RestaurantOut"]; canEdit: boolean }) {
  const [result, action, pending] = useActionState<RestaurantResult, FormData>(saveRestaurant, null);
  const router = useRouter();
  const currencies = CURRENCIES.includes(restaurant.currency) ? CURRENCIES : [restaurant.currency, ...CURRENCIES];
  // Browsers list some zones under an older name (Chromium: Asia/Calcutta, not Asia/Kolkata). Keep
  // the saved one selectable, or saving would quietly switch to the first zone in the list.
  const zones = ZONES.includes(restaurant.timezone) ? ZONES : [restaurant.timezone, ...ZONES];
  return (
    // key: after a save the page re-renders with the new version; the form starts from it.
    <form key={restaurant.version} action={action} className="grid max-w-md gap-5">
      <input type="hidden" name="version" value={restaurant.version} />
      <fieldset disabled={!canEdit || pending} className="grid gap-5">
        <label className="grid gap-1.5 text-sm font-medium">
          Name
          <input name="name" required maxLength={100} defaultValue={restaurant.name} className="field" />
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          Time zone
          <select name="timezone" defaultValue={restaurant.timezone} aria-describedby="tz-hint" className="field">
            {zones.map((z) => (
              <option key={z}>{z}</option>
            ))}
          </select>
          <span id="tz-hint" className="font-normal text-fg-muted">
            Business days, shifts and checklist due times follow it. Past days keep the dates they were recorded under.
          </span>
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          Currency
          <select name="currency" defaultValue={restaurant.currency} className="field max-w-32">
            {currencies.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </label>
      </fieldset>
      {result && "message" in result && (
        <div role="alert" className="grid gap-2 rounded-md bg-danger-bg p-3 text-sm text-danger">
          <p className="flex gap-2">
            <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
            {result.message}
          </p>
          {result.conflict && (
            <button type="button" onClick={() => router.refresh()} className="btn-secondary justify-self-start">
              Reload
            </button>
          )}
        </div>
      )}
      {result && "saved" in result && (
        <p role="status" className="flex gap-2 text-sm">
          <Check aria-hidden className="mt-0.5 size-4 shrink-0" />
          Saved.
        </p>
      )}
      {canEdit ? (
        <button type="submit" disabled={pending} className="btn-primary justify-self-start">
          {pending ? "Saving…" : "Save"}
        </button>
      ) : (
        <p className="text-sm text-fg-muted">Only an owner can change these.</p>
      )}
    </form>
  );
}
