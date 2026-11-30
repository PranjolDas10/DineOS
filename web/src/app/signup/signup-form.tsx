"use client";

import { useActionState, useEffect, useState } from "react";
import { CircleAlert } from "lucide-react";

import { signup } from "../actions";

const CURRENCIES = ["USD", "CAD", "GBP", "EUR", "AUD", "INR"];
const ZONES = Intl.supportedValuesOf("timeZone");

export function SignupForm() {
  const [error, action, pending] = useActionState(signup, null);
  // Controlled, because React resets an uncontrolled form after every action, errors included:
  // a retry must not silently fall back to the default zone or lose what was typed.
  const [fields, setFields] = useState({ restaurant: "", timezone: "America/New_York", currency: "USD", email: "" });
  const bind = (name: keyof typeof fields) => ({
    name,
    value: fields[name],
    onChange: (e: { currentTarget: { value: string } }) => {
      const value = e.currentTarget.value;
      setFields((f) => ({ ...f, [name]: value }));
    },
  });
  // The browser's own zone is the likely answer; the server can't know it, so set it after mount.
  useEffect(() => {
    const local = Intl.DateTimeFormat().resolvedOptions().timeZone;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- a one-time read of a browser-only value
    if (ZONES.includes(local)) setFields((f) => ({ ...f, timezone: local }));
  }, []);
  return (
    <form action={action} className="mt-8 grid gap-5" aria-describedby={error ? "signup-error" : undefined}>
      <label className="grid gap-1.5 text-sm font-medium">
        Restaurant name
        <input {...bind("restaurant")} required maxLength={100} autoComplete="organization" className="field" />
      </label>
      <div className="grid grid-cols-[minmax(0,1fr)_6rem] gap-3">
        <label className="grid gap-1.5 text-sm font-medium">
          Time zone
          <select {...bind("timezone")} className="field">
            {ZONES.map((z) => (
              <option key={z}>{z}</option>
            ))}
          </select>
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          Currency
          <select {...bind("currency")} className="field">
            {CURRENCIES.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </label>
      </div>
      <p className="-mt-3 text-sm text-fg-muted">Days, shifts and checklists follow this time zone.</p>
      <label className="grid gap-1.5 text-sm font-medium">
        Your email
        <input {...bind("email")} type="email" required autoComplete="username" className="field" />
      </label>
      <label className="grid gap-1.5 text-sm font-medium">
        Password
        <input
          name="password"
          type="password"
          required
          minLength={8}
          autoComplete="new-password"
          aria-describedby="password-hint"
          className="field"
        />
        <span id="password-hint" className="font-normal text-fg-muted">
          At least 8 characters.
        </span>
      </label>
      {error && (
        <p id="signup-error" role="alert" className="flex gap-2 rounded-md bg-danger-bg p-3 text-danger">
          <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0" />
          {error}
        </p>
      )}
      <button type="submit" disabled={pending} className="btn-primary">
        {pending ? "Creating…" : "Create restaurant"}
      </button>
    </form>
  );
}
