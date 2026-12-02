import type { Metadata } from "next";
import Link from "@/components/link";

import { Mark } from "@/components/mark";

import { ResetForm } from "./reset-form";

export const metadata: Metadata = { title: "Choose a new password" };

// From the emailed link or one a manager passed on. Public: the token in the URL is the credential.
// No lookup first: a bad link says so on submit, which saves a request on every good one.
export default async function ResetPasswordPage({ params }: PageProps<"/reset-password/[token]">) {
  const { token } = await params;
  return (
    <main className="grid min-h-dvh place-items-center bg-surface px-4 py-12">
      <div className="w-full max-w-sm">
        <p className="mb-12 flex items-center gap-2.5 font-semibold tracking-tight">
          <Mark /> DineOS
        </p>
        <h1 className="text-3xl font-semibold text-balance">Choose a new password</h1>
        <p className="mt-2 text-fg-muted">You&apos;ll be signed out everywhere else, phones included.</p>
        <ResetForm token={token} />
        <p className="mt-6 text-sm text-fg-muted">
          Link not working?{" "}
          <Link href="/forgot-password" className="link font-medium text-fg">
            Get a new one
          </Link>
        </p>
      </div>
    </main>
  );
}
