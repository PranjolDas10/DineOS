import type { Metadata } from "next";
import Link from "@/components/link";

import { Mark } from "@/components/mark";

import { SignupForm } from "./signup-form";

export const metadata: Metadata = { title: "Create your restaurant" };

// A new owner, alone, no developer: one short form, then straight into their (empty) dashboard.
export default function SignupPage() {
  return (
    <main className="grid min-h-dvh place-items-center bg-surface px-4 py-12">
      <div className="w-full max-w-sm">
        <p className="mb-12 flex items-center gap-2.5 font-semibold tracking-tight">
          <Mark /> DineOS
        </p>
        <h1 className="text-3xl font-semibold text-balance">Create your restaurant</h1>
        <p className="mt-2 text-fg-muted">
          You&apos;ll be its owner. Invite your team from Settings afterwards. Already on DineOS? Use your
          password and the restaurant is added to your account.
        </p>
        <SignupForm />
        <p className="mt-6 text-sm text-fg-muted">
          Have an account?{" "}
          <Link href="/login" className="link font-medium text-fg">
            Sign in
          </Link>
        </p>
      </div>
    </main>
  );
}
