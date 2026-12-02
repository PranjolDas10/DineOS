import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = { title: "Not available" };

/** Where a 403 from the API lands: the page exists, this role can't see it. */
export default function NotAllowedPage() {
  return (
    <div className="mx-auto grid max-w-xl justify-items-start gap-4 py-12">
      <h1 className="text-2xl font-semibold">Not available for your role</h1>
      <p className="text-fg-muted">This page is for owners and managers. If you need it, ask an owner to change your role.</p>
      <Link href="/" className="btn-secondary">
        Go to your home page
      </Link>
    </div>
  );
}
