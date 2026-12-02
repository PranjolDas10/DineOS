import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { CircleAlert, CircleCheck, CircleDashed, Clock } from "lucide-react";
import type { ReactNode } from "react";

import { api, me, must } from "@/lib/api";

import { AutoAccept, CopyField, DisconnectButton, PickupSetup, UberConnectForm } from "./controls";

export const metadata: Metadata = { title: "Integrations" };

function Status({ kind, children }: { kind: "on" | "off" | "wait"; children: ReactNode }) {
  const look = {
    on: ["bg-ok-bg text-ok", CircleCheck],
    off: ["bg-surface-sunken text-fg-muted", CircleDashed],
    wait: ["bg-warn-bg text-warn", Clock],
  }[kind] as [string, typeof CircleCheck];
  const Icon = look[1];
  return (
    <span className={`badge ${look[0]}`}>
      <Icon aria-hidden className="size-3.5" />
      {children}
    </span>
  );
}

function Card({ id, title, status, intro, children }: { id: string; title: string; status: ReactNode; intro: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="panel grid gap-5 p-5">
      <div className="grid gap-1">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <h2 id={id} className="text-lg font-semibold">
            {title}
          </h2>
          {status}
        </div>
        <p className="max-w-[65ch] text-sm text-fg-muted">{intro}</p>
      </div>
      {children}
    </section>
  );
}

// Owner at night: where each channel's orders come from, and what to paste where to turn one on.
const UBER_ERRORS: Record<string, string> = {
  "400": "That Uber sign-in link expired. Connect again.",
  "403": "That Uber sign-in was started by someone else. Connect again from this page.",
  "502": "Uber didn't confirm the sign-in. Try again.",
  "503": "This server has no Uber Eats app yet.",
};

/** What happened when Uber sent the owner back (uber-callback). */
function uberResult(q: Record<string, string | string[] | undefined>): { ok: boolean; text: string } | null {
  const one = (k: string) => (typeof q[k] === "string" ? q[k] : "");
  if (one("uber") === "cancelled") return { ok: false, text: "Uber sign-in was cancelled. Nothing changed." };
  if (one("uber") === "error") return { ok: false, text: UBER_ERRORS[one("status")] ?? "Couldn't finish connecting Uber Eats. Try again." };
  if (one("uber") !== "done") return null;
  const connected = Number(one("connected")) || 0;
  const taken = Number(one("taken")) || 0;
  const parts = [
    connected === 0 ? "That Uber account manages no stores we could connect." : `Connected ${connected} ${connected === 1 ? "store" : "stores"}.`,
    taken > 0 ? `${taken} ${taken === 1 ? "store is" : "stores are"} already connected to another restaurant.` : "",
  ];
  return { ok: connected > 0, text: parts.filter(Boolean).join(" ") };
}

export default async function IntegrationsPage({ searchParams }: PageProps<"/settings/integrations">) {
  const result = uberResult(await searchParams);
  const who = await me();
  if (who.role === "staff") redirect("/not-allowed");
  const client = await api();
  const { items, webhook_base_url: base, uber_eats_configured, doordash_configured } = must(await client.GET("/v1/integrations"));
  const uber = items.filter((i) => i.provider === "uber_eats");
  const doordash = items.filter((i) => i.provider === "doordash");
  const pickup = items.find((i) => i.provider === "pickup") ?? null;
  // A server on this computer only: the addresses below work for testing, not for Uber or DoorDash.
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(URL.parse(base)?.hostname ?? "");

  return (
    <div className="rise mx-auto grid max-w-3xl gap-6 [&>*]:min-w-0">
      <div>
        <h1 className="text-2xl font-semibold">Integrations</h1>
        <p className="text-fg-muted">
          Connect the places {who.restaurant} gets orders from. Orders from every channel land in Orders and the profit report.
        </p>
      </div>
      {local && (
        <p role="status" className="flex gap-2 rounded-md bg-warn-bg p-3 text-sm text-warn">
          <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
          <span>This DineOS server isn&apos;t on the internet yet, so delivery apps can&apos;t send orders to it. The addresses below are for testing.</span>
        </p>
      )}

      <Card
        id="uber-heading"
        title="Uber Eats"
        intro="Orders arrive as webhooks. DineOS fetches each order from Uber, records it, and can accept it for you."
        status={uber.length > 0 ? <Status kind="on">{uber.length === 1 ? "Store connected" : `${uber.length} stores connected`}</Status> : <Status kind="off">Not connected</Status>}
      >
        {!uber_eats_configured && (
          <p role="status" className="flex gap-2 rounded-md bg-warn-bg p-3 text-sm text-warn">
            <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
            <span>
              Uber Eats isn&apos;t turned on for this DineOS server yet, so orders can&apos;t come in from it. Whoever runs your server sets
              this up once; see &quot;For whoever runs the server&quot; below.
            </span>
          </p>
        )}
        {result && (
          <p role="status" className={`flex gap-2 rounded-md p-3 text-sm ${result.ok ? "bg-ok-bg text-ok" : "bg-warn-bg text-warn"}`}>
            {result.ok ? <CircleCheck aria-hidden className="mt-0.5 size-4 shrink-0" /> : <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />}
            <span>{result.text}</span>
          </p>
        )}
        <CopyField label="Webhook URL" value={`${base}/v1/webhooks/uber-eats`} />
        <ol className="grid list-decimal gap-1.5 pl-5 text-sm">
          <li>In your Uber Eats developer app, set the webhook URL to the one above. Uber signs every webhook with your app&apos;s client secret, and DineOS checks the signature.</li>
          <li>
            Connect with Uber below and sign in with the Uber Eats account that manages your stores. Uber tells DineOS which stores that account
            runs, so nobody can connect a store that isn&apos;t theirs. A store belongs to one restaurant at a time.
          </li>
          <li>Place a test order. It shows up in Orders within a few seconds.</li>
        </ol>
        {uber.length > 0 && (
          <ul className="divide-y divide-line rounded-md border border-line">
            {uber.map((i) => (
              <li key={i.id} className="grid gap-3 px-4 py-3">
                <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
                  <p className="min-w-0">
                    <span className="block text-sm text-fg-muted">Store ID</span>
                    <span className="block font-mono text-sm break-all">{i.external_store_id}</span>
                  </p>
                  <DisconnectButton id={i.id} name={`Uber Eats store ${i.external_store_id}`} warning="Its orders stop arriving until you connect it again." />
                </div>
                <AutoAccept id={i.id} checked={i.auto_accept} />
              </li>
            ))}
          </ul>
        )}
        <div className="grid gap-2 border-t border-line pt-4">
          <h3 className="text-sm font-semibold">{uber.length > 0 ? "Connect more stores" : "Connect your stores"}</h3>
          <UberConnectForm another={uber.length > 0} />
        </div>
      </Card>

      <Card
        id="pickup-heading"
        title="Pickup website or phone system"
        intro="Your own site or phone system posts each order to DineOS, signed with a secret only you hold. Each change to an order is a new version, so late or repeated posts never overwrite newer ones."
        status={pickup ? <Status kind="on">On</Status> : <Status kind="off">Off</Status>}
      >
        <PickupSetup id={pickup?.id ?? null} url={`${base}/v1/webhooks/pickup/${who.tenant_id}`} />
        <details className="text-sm">
          <summary className="cursor-pointer font-medium">Signing and order format</summary>
          <div className="mt-2 grid max-w-[65ch] gap-2 text-fg-muted">
            <p>
              Send <code>X-DineOS-Signature</code>: the lowercase hex HMAC-SHA256 of the raw request body, keyed with the secret.
            </p>
            <p>
              Body: <code>order_id</code>, <code>version</code> (goes up by at least one per change), <code>placed_at</code> with a UTC offset,{" "}
              <code>status</code> (<code>completed</code> or <code>cancelled</code>), <code>tax_cents</code>, <code>tip_cents</code> and{" "}
              <code>items</code> (<code>name</code>, <code>quantity</code>, <code>unit_price_cents</code>).
            </p>
            <p>The answer is new, updated, duplicate or stale, so your system can log what happened.</p>
          </div>
        </details>
      </Card>

      <Card
        id="doordash-heading"
        title="DoorDash"
        intro="DoorDash only gives Marketplace webhooks to approved partners. Until DoorDash grants partner access, there is nothing to connect."
        status={
          doordash.some((i) => i.status === "verified") ? (
            <Status kind="on">Store connected</Status>
          ) : doordash.length > 0 ? (
            <Status kind="wait">Waiting for verification</Status>
          ) : doordash_configured ? (
            <Status kind="wait">Ready, waiting for a store</Status>
          ) : (
            <Status kind="wait">Needs partner access</Status>
          )
        }
      >
        <ol className="grid list-decimal gap-1.5 pl-5 text-sm">
          <li>Get partner access in the DoorDash developer portal.</li>
          <li>
            Ask whoever runs your DineOS server to add the webhook password you set in the portal.{" "}
            {doordash_configured ? "It is set on this server." : "It isn't set on this server yet."}
          </li>
          <li>Register the webhook URL below, then check an order against a sandbox order.</li>
        </ol>
        <CopyField label="Webhook URL" value={`${base}/v1/webhooks/doordash`} />
        {doordash.length > 0 && (
          <ul className="divide-y divide-line rounded-md border border-line">
            {doordash.map((i) => (
              <li key={i.id} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-3">
                <p className="grid min-w-0 gap-1">
                  <span className="font-mono text-sm break-all">{i.external_store_id}</span>
                  {i.status === "pending" && (
                    <span className="text-sm text-fg-muted">
                      <Status kind="wait">Waiting for verification</Status> No orders arrive until DineOS confirms the store with DoorDash.
                    </span>
                  )}
                </p>
                <DisconnectButton id={i.id} name={`DoorDash store ${i.external_store_id}`} warning="Its orders stop arriving until you connect it again." />
              </li>
            ))}
          </ul>
        )}
      </Card>

      <details className="panel p-4 text-sm">
        <summary className="cursor-pointer font-medium">For whoever runs the server</summary>
        <ul className="mt-3 grid list-disc gap-1.5 pl-5 text-fg-muted">
          <li>
            Uber Eats: set <code>UBER_EATS_CLIENT_ID</code> and <code>UBER_EATS_CLIENT_SECRET</code> on the API.
          </li>
          <li>
            DoorDash: set <code>DOORDASH_WEBHOOK_SECRET</code> on the API to the Authorization value entered for the webhook in the DoorDash portal.
          </li>
          <li>
            Webhook addresses use <code>PUBLIC_API_URL</code>; set it to the API&apos;s public https address.
          </li>
        </ul>
      </details>
    </div>
  );
}
