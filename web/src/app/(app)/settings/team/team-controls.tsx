"use client";

import { useActionState, useState, useTransition } from "react";
import { Check, CircleAlert, Copy, Link2 } from "lucide-react";

import { createInvite, removeMember, revokeInvite, setRole, type InviteResult } from "./actions";

type Role = "owner" | "manager" | "staff";
const ROLES: { value: Role; label: string }[] = [
  { value: "staff", label: "Staff" },
  { value: "manager", label: "Manager" },
  { value: "owner", label: "Owner" },
];

function Problem({ id, text }: { id?: string; text: string }) {
  return (
    <p id={id} role="alert" className="flex gap-2 rounded-md bg-danger-bg p-3 text-sm text-danger">
      <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
      {text}
    </p>
  );
}

export function InviteForm({ canInviteOwner }: { canInviteOwner: boolean }) {
  const [result, action, pending] = useActionState<InviteResult, FormData>(createInvite, null);
  const [copied, setCopied] = useState(false);
  return (
    <div className="grid gap-4">
      <form action={action} className="flex flex-wrap items-end gap-3" onSubmit={() => setCopied(false)}>
        <label className="grid min-w-[14rem] flex-1 gap-1.5 text-sm font-medium">
          Email
          <input name="email" type="email" required className="field" />
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          Role
          <select name="role" defaultValue="staff" className="field">
            {ROLES.filter((r) => canInviteOwner || r.value !== "owner").map((r) => (
              <option key={r.value} value={r.value}>
                {r.label}
              </option>
            ))}
          </select>
        </label>
        <button type="submit" disabled={pending} className="btn-primary">
          <Link2 aria-hidden className="size-4" />
          {pending ? "Creating…" : "Create invite link"}
        </button>
      </form>
      {result?.error && <Problem text={result.error} />}
      {result?.url && (
        <div className="grid gap-2 rounded-md border border-line bg-surface-sunken p-3">
          <p className="text-sm">
            Send this link to <span className="font-medium">{result.email}</span>. It&apos;s shown only now.
          </p>
          <div className="flex gap-2">
            <input
              readOnly
              aria-label="Invite link"
              value={result.url}
              onFocus={(e) => e.currentTarget.select()}
              className="field min-w-0 flex-1 font-mono text-sm"
            />
            <button
              type="button"
              className="btn-secondary"
              onClick={() => navigator.clipboard.writeText(result.url!).then(() => setCopied(true))}
            >
              {copied ? <Check aria-hidden className="size-4" /> : <Copy aria-hidden className="size-4" />}
              {copied ? "Copied" : "Copy"}
            </button>
          </div>
          <p role="status" className="sr-only">
            {copied ? "Link copied" : ""}
          </p>
        </div>
      )}
    </div>
  );
}

export function MemberControls({ userId, email, role }: { userId: string; email: string; role: Role }) {
  const [pending, start] = useTransition();
  const [error, setError] = useState<string | null>(null);
  return (
    <div className="flex flex-wrap items-center gap-2 max-sm:w-full">
      <select
        aria-label={`Role for ${email}`}
        defaultValue={role}
        disabled={pending}
        onChange={(e) => {
          const next = e.currentTarget.value as Role;
          start(async () => setError(await setRole(userId, next)));
        }}
        className="field min-h-9 text-sm"
      >
        {ROLES.map((r) => (
          <option key={r.value} value={r.value}>
            {r.label}
          </option>
        ))}
      </select>
      <button
        type="button"
        disabled={pending}
        className="btn-secondary min-h-9 text-sm"
        onClick={() => {
          if (confirm(`Remove ${email}? They're signed out of this restaurant.`)) {
            start(async () => setError(await removeMember(userId)));
          }
        }}
      >
        Remove
      </button>
      {error && <Problem text={error} />}
    </div>
  );
}

export function RevokeButton({ inviteId, email }: { inviteId: string; email: string }) {
  const [pending, start] = useTransition();
  return (
    <button
      type="button"
      disabled={pending}
      aria-label={`Revoke the invite for ${email}`}
      className="btn-secondary min-h-9 text-sm"
      onClick={() => start(() => revokeInvite(inviteId))}
    >
      {pending ? "Revoking…" : "Revoke"}
    </button>
  );
}
