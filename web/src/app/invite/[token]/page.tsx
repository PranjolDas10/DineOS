import type { Metadata } from "next";
import Link from "@/components/link";
import { CircleAlert } from "lucide-react";

import { Mark } from "@/components/mark";
import type { Schemas } from "@/lib/api";
import { authRequest } from "@/lib/session";

import { AcceptForm } from "./accept-form";

export const metadata: Metadata = { title: "Join your team" };

const ROLE = { owner: "an owner", manager: "a manager", staff: "staff" } as const;

// The link an owner copied into a text message. Public: the token in the URL is the credential.
export default async function InvitePage({ params }: PageProps<"/invite/[token]">) {
  const { token } = await params;
  const response = await authRequest("invites/lookup", { token }).catch(() => null);
  const invite: Schemas["InvitePreview"] | null = response?.ok ? await response.json() : null;
  return (
    <main className="grid min-h-dvh place-items-center bg-surface px-4 py-12">
      <div className="w-full max-w-sm">
        <p className="mb-12 flex items-center gap-2.5 font-semibold tracking-tight">
          <Mark /> DineOS
        </p>
        {invite ? (
          <>
            <h1 className="text-3xl font-semibold text-balance">Join {invite.restaurant}</h1>
            <p className="mt-2 text-fg-muted">
              You&apos;re invited as {ROLE[invite.role]}, as <span className="font-medium text-fg">{invite.email}</span>.
            </p>
            <AcceptForm token={token} email={invite.email} accountExists={invite.account_exists} />
          </>
        ) : (
          <>
            <h1 className="text-3xl font-semibold text-balance">This invite can&apos;t be used</h1>
            <p role="alert" className="mt-4 flex gap-2 rounded-md bg-danger-bg p-3 text-danger">
              <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0" />
              {response && response.status !== 410
                ? "Can't reach the DineOS server right now. Reload in a moment."
                : "The link was already used, revoked, or is older than 7 days. Ask for a new one."}
            </p>
            <p className="mt-6 text-sm text-fg-muted">
              <Link href="/login" className="link font-medium text-fg">
                Sign in
              </Link>{" "}
              if you already joined.
            </p>
          </>
        )}
      </div>
    </main>
  );
}
