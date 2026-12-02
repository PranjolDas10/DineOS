import type { Metadata } from "next";

import { me } from "@/lib/api";

import { PasswordForm, SignOutEverywhere } from "./account-forms";

export const metadata: Metadata = { title: "Account" };

// Anyone signed in, staff too: the password is theirs, not the restaurant's.
export default async function AccountPage() {
  const who = await me();
  return (
    <div className="rise mx-auto grid max-w-3xl gap-6 [&>*]:min-w-0">
      <div>
        <h1 className="text-2xl font-semibold">Account</h1>
        <p className="text-fg-muted">
          Signed in as <span className="font-medium text-fg">{who.email}</span>. One password for every restaurant
          you belong to.
        </p>
      </div>

      <section aria-labelledby="password-heading" className="panel grid gap-4 p-5">
        <div>
          <h2 id="password-heading" className="font-semibold">
            Change password
          </h2>
          <p className="text-sm text-fg-muted">Every other device is signed out. This one stays signed in.</p>
        </div>
        <PasswordForm email={who.email ?? ""} />
      </section>

      <section aria-labelledby="everywhere-heading" className="panel grid gap-4 p-5">
        <div>
          <h2 id="everywhere-heading" className="font-semibold">
            Sign out everywhere
          </h2>
          <p className="text-sm text-fg-muted">
            Lost a phone, or signed in on a shared computer? This signs you out on every device and in every restaurant,
            this one included.
          </p>
        </div>
        <SignOutEverywhere />
      </section>
    </div>
  );
}
