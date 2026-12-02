"use client";

import { useActionState } from "react";
import { CircleAlert } from "lucide-react";

import { resetPassword } from "../../actions";

export function ResetForm({ token }: { token: string }) {
  const [error, action, pending] = useActionState(resetPassword, null);
  return (
    <form action={action} className="mt-8 grid gap-5" aria-describedby={error ? "reset-error" : undefined}>
      <input type="hidden" name="token" value={token} />
      <label className="grid gap-1.5 text-sm font-medium">
        New password
        <input
          name="password"
          type="password"
          required
          minLength={8}
          autoComplete="new-password"
          aria-describedby="reset-hint"
          className="field"
        />
        <span id="reset-hint" className="font-normal text-fg-muted">
          At least 8 characters.
        </span>
      </label>
      {error && (
        <p id="reset-error" role="alert" className="flex gap-2 rounded-md bg-danger-bg p-3 text-danger">
          <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0" />
          {error}
        </p>
      )}
      <button type="submit" disabled={pending} className="btn-primary">
        {pending ? "Saving…" : "Save and sign in"}
      </button>
    </form>
  );
}
