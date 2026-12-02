import type { Metadata } from "next";
import Link from "@/components/link";
import { connection } from "next/server";
import { Camera, ListChecks, Package, Smartphone } from "lucide-react";

import { me } from "@/lib/api";

export const metadata: Metadata = { title: "Phone app" };

const USES = [
  { icon: ListChecks, text: "Tick off the closing checklist, with a photo when it asks for one." },
  { icon: Package, text: "Count stock and log waste, even with no signal: it sends when you're back online." },
  { icon: Camera, text: "Scan a supplier receipt in one tap." },
];

// Where staff land after joining: the work happens on the phone, so say how to get it.
export default async function GetAppPage() {
  await connection(); // ANDROID_APP_URL is read per request, not baked in at build
  const who = await me();
  const store = process.env.ANDROID_APP_URL;
  return (
    <div className="mx-auto grid max-w-2xl gap-6 [&>*]:min-w-0">
      <div>
        <h1 className="text-2xl font-semibold">Get DineOS on your phone</h1>
        <p className="text-fg-muted">
          You&apos;re on the team at {who.restaurant}. Sign in on the app with{" "}
          <span className="font-medium text-fg">{who.email}</span> and your DineOS password.
        </p>
      </div>
      <section aria-labelledby="install-heading" className="panel grid gap-4 p-5">
        <h2 id="install-heading" className="flex items-center gap-2 font-semibold">
          <Smartphone aria-hidden className="size-4" />
          Android
        </h2>
        {store ? (
          <a href={store} className="btn-primary justify-self-start">
            Get it on Google Play
          </a>
        ) : (
          <p className="text-fg-muted">The app isn&apos;t in the Play Store yet. Ask your manager for the download link.</p>
        )}
        <p className="text-sm text-fg-muted">No iPhone app yet. On an iPhone, use this site in Safari.</p>
      </section>
      <section aria-labelledby="uses-heading" className="grid gap-3">
        <h2 id="uses-heading" className="font-semibold">
          What you do on it
        </h2>
        <ul className="grid gap-3">
          {USES.map(({ icon: Icon, text }) => (
            <li key={text} className="flex gap-3">
              <Icon aria-hidden className="mt-0.5 size-4 shrink-0 text-fg-muted" />
              {text}
            </li>
          ))}
        </ul>
      </section>
      <p className="text-sm text-fg-muted">
        Here on the web you can see{" "}
        <Link href="/checklists" className="link font-medium text-fg">
          tonight&apos;s checklist
        </Link>{" "}
        and{" "}
        <Link href="/stock" className="link font-medium text-fg">
          stock
        </Link>
        .
      </p>
    </div>
  );
}
