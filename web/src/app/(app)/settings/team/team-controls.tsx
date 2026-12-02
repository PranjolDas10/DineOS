"use client";

import { useActionState, useState, useTransition } from "react";
import { Check, CircleAlert, Copy, Link2 } from "lucide-react";

import { createInvite, makeResetLink, removeMember, revokeInvite, setRole, type InviteResult, type ResetLinkResult } from "./actions";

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

function CopyLink({ label, url }: { label: string; url: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex gap-2">
      <input
        readOnly
        aria-label={label}
        value={url}
        onFocus={(e) => e.currentTarget.select()}
        className="field min-w-0 flex-1 font-mono text-sm"
      />
      <button
        type="button"
        className="btn-secondary"
        onClick={() => navigator.clipboard.writeText(url).then(() => setCopied(true))}
      >
        {copied ? <Check aria-hidden className="size-4" /> : <Copy aria-hidden className="size-4" />}
        {copied ? "Copied" : "Copy"}
      </button>
      <p role="status" className="sr-only">
        {copied ? "Link copied" : ""}
      </p>
    </div>
  );
}

export function InviteForm({ canInviteOwner }: { canInviteOwner: boolean }) {
  const [result, action, pending] = useActionState<InviteResult, FormData>(createInvite, null);
  return (
    <div className="grid gap-4">
      <form action={action} className="flex flex-wrap items-end gap-3">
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
            {result.emailed ? (
              <>
                We emailed the link to <span className="font-medium">{result.email}</span>. You can also send it yourself:
              </>
            ) : (
              <>
                Send this link to <span className="font-medium">{result.email}</span>. It&apos;s shown only now.
              </>
            )}
          </p>
          <CopyLink key={result.url} label="Invite link" url={result.url} />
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

/** For a member who can't get email: a 30-minute link to pass on in person or by text. */
export function ResetLinkButton({ userId, email }: { userId: string; email: string }) {
  const [pending, start] = useTransition();
  const [result, setResult] = useState<ResetLinkResult | null>(null);
  return (
    <div className="grid gap-2 max-sm:w-full sm:contents">
      <button
        type="button"
        disabled={pending}
        aria-label={`Make a password reset link for ${email}`}
        className="btn-secondary min-h-9 text-sm"
        onClick={() => start(async () => setResult(await makeResetLink(userId)))}
      >
        {pending ? "Making…" : "Reset link"}
      </button>
      {result && "error" in result && <Problem text={result.error} />}
      {result && "url" in result && (
        <div className="grid w-full basis-full gap-2 rounded-md border border-line bg-surface-sunken p-3">
          <p className="text-sm">
            {result.emailed ? "We emailed it to them too. " : ""}
            Give this to <span className="font-medium">{email}</span>. It works once, for 30 minutes, and signs them out
            everywhere else.
          </p>
          <CopyLink label={`Reset link for ${email}`} url={result.url} />
        </div>
      )}
    </div>
  );
}
