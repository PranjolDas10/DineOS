"use client";

import { useActionState } from "react";
import { CircleAlert, MailCheck } from "lucide-react";

import { requestReset, type ResetRequest } from "../actions";

export function ForgotForm() {
  const [state, action, pending] = useActionState<ResetRequest, FormData>(requestReset, null);
  if (state && "sentTo" in state) {
    return (
      <div role="status" className="mt-8 grid gap-3">
        <p className="flex gap-2 font-medium">
          <MailCheck aria-hidden className="mt-0.5 size-5 shrink-0" />
          Check {state.sentTo}
        </p>
        <p className="text-fg-muted">
          If it has a DineOS account, a reset link is on its way. The link works once, for 30 minutes.
        </p>
        <p className="text-fg-muted">
          No email after a few minutes? Ask an owner or manager of your restaurant to make you a reset link from
          Team.
        </p>
      </div>
    );
  }
  const error = state && "error" in state ? state.error : null;
  return (
    <form action={action} className="mt-8 grid gap-5" aria-describedby={error ? "forgot-error" : undefined}>
      <label className="grid gap-1.5 text-sm font-medium">
        Email
        <input name="email" type="email" autoComplete="username" required className="field" />
      </label>
      {error && (
        <p id="forgot-error" role="alert" className="flex gap-2 rounded-md bg-danger-bg p-3 text-danger">
          <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0" />
          {error}
        </p>
      )}
      <button type="submit" disabled={pending} className="btn-primary">
        {pending ? "Sending…" : "Email me a reset link"}
      </button>
    </form>
  );
}
