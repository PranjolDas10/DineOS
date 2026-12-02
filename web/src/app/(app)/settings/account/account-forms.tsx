"use client";

import { useActionState, useState, useTransition } from "react";
import { Check, CircleAlert, LogOut } from "lucide-react";

import { changePassword, signOutEverywhere, type PasswordResult } from "./actions";

export function PasswordForm({ email }: { email: string }) {
  const [result, action, pending] = useActionState<PasswordResult, FormData>(changePassword, null);
  return (
    <form action={action} className="grid max-w-sm gap-4">
      {/* For password managers: which account this password belongs to. */}
      <input type="hidden" name="username" autoComplete="username" value={email} />
      <label className="grid gap-1.5 text-sm font-medium">
        Current password
        <input name="current" type="password" required autoComplete="current-password" className="field" />
      </label>
      <label className="grid gap-1.5 text-sm font-medium">
        New password
        <input
          name="new"
          type="password"
          required
          minLength={8}
          autoComplete="new-password"
          aria-describedby="new-hint"
          className="field"
        />
        <span id="new-hint" className="font-normal text-fg-muted">
          At least 8 characters.
        </span>
      </label>
      {result && "error" in result && (
        <p role="alert" className="flex gap-2 rounded-md bg-danger-bg p-3 text-sm text-danger">
          <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
          {result.error}
        </p>
      )}
      {result && "done" in result && (
        <p role="status" className="flex gap-2 text-sm">
          <Check aria-hidden className="mt-0.5 size-4 shrink-0" />
          Password changed. Other devices are signed out.
        </p>
      )}
      <button type="submit" disabled={pending} className="btn-primary justify-self-start">
        {pending ? "Saving…" : "Change password"}
      </button>
    </form>
  );
}

export function SignOutEverywhere() {
  const [pending, start] = useTransition();
  const [error, setError] = useState<string | null>(null);
  return (
    <div className="grid gap-3">
      <button
        type="button"
        disabled={pending}
        className="btn-secondary justify-self-start"
        onClick={() => {
          if (confirm("Sign out on every device? You'll need your password to sign back in.")) {
            start(async () => setError(await signOutEverywhere()));
          }
        }}
      >
        <LogOut aria-hidden className="size-4" />
        {pending ? "Signing out…" : "Sign out everywhere"}
      </button>
      {error && (
        <p role="alert" className="flex gap-2 rounded-md bg-danger-bg p-3 text-sm text-danger">
          <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
          {error}
        </p>
      )}
    </div>
  );
}
