"use client";

import { useActionState } from "react";
import { CircleAlert } from "lucide-react";

import { acceptInvite } from "../../actions";

/** An existing account proves itself with its password; a new one chooses a password here. */
export function AcceptForm({ token, email, accountExists }: { token: string; email: string; accountExists: boolean }) {
  const [error, action, pending] = useActionState(acceptInvite, null);
  return (
    <form action={action} className="mt-8 grid gap-5" aria-describedby={error ? "accept-error" : undefined}>
      <input type="hidden" name="token" value={token} />
      {/* For password managers: which account this password belongs to. */}
      <input type="hidden" name="username" autoComplete="username" value={email} />
      <label className="grid gap-1.5 text-sm font-medium">
        {accountExists ? "Your DineOS password" : "Choose a password"}
        <input
          name="password"
          type="password"
          required
          minLength={accountExists ? undefined : 8}
          autoComplete={accountExists ? "current-password" : "new-password"}
          aria-describedby="accept-hint"
          className="field"
        />
        <span id="accept-hint" className="font-normal text-fg-muted">
          {accountExists
            ? "This email already has an account. The restaurant is added to it."
            : "At least 8 characters. You'll sign in with this email and password."}
        </span>
      </label>
      {error && (
        <p id="accept-error" role="alert" className="flex gap-2 rounded-md bg-danger-bg p-3 text-danger">
          <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0" />
          {error}
        </p>
      )}
      <button type="submit" disabled={pending} className="btn-primary">
        {pending ? "Joining…" : "Join the team"}
      </button>
    </form>
  );
}
