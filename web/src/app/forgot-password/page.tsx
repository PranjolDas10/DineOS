import type { Metadata } from "next";
import Link from "@/components/link";

import { Mark } from "@/components/mark";

import { ForgotForm } from "./forgot-form";

export const metadata: Metadata = { title: "Reset your password" };

// Owner on the floor, locked out: one field, then the way back in, email or not.
export default function ForgotPasswordPage() {
  return (
    <main className="grid min-h-dvh place-items-center bg-surface px-4 py-12">
      <div className="w-full max-w-sm">
        <p className="mb-12 flex items-center gap-2.5 font-semibold tracking-tight">
          <Mark /> DineOS
        </p>
        <h1 className="text-3xl font-semibold text-balance">Reset your password</h1>
        <p className="mt-2 text-fg-muted">We&apos;ll email you a link to choose a new one.</p>
        <ForgotForm />
        <p className="mt-6 text-sm text-fg-muted">
          Remembered it?{" "}
          <Link href="/login" className="link font-medium text-fg">
            Sign in
          </Link>
        </p>
      </div>
    </main>
  );
}
