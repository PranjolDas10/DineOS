"use client";

import { useActionState, useOptimistic, useState, useTransition } from "react";
import { Check, CircleAlert, Copy, KeyRound, Plug, RefreshCw } from "lucide-react";

import {
  connectUberEats,
  disconnect,
  enablePickup,
  rotatePickupSecret,
  setAutoAccept,
  type ConnectResult,
  type SecretResult,
} from "./actions";

function Problem({ text }: { text: string }) {
  return (
    <p role="alert" className="flex gap-2 rounded-md bg-danger-bg p-3 text-sm text-danger">
      <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
      {text}
    </p>
  );
}

/** A value to select and copy: a read-only field plus a Copy button. `multiline` for a script. */
export function CopyField({ label, value, multiline }: { label: string; value: string; multiline?: boolean }) {
  const [copied, setCopied] = useState(false);
  const shared = "field min-w-0 flex-1 font-mono text-sm";
  return (
    <div className="grid gap-1.5">
      <p className="text-sm font-medium">{label}</p>
      <div className="flex gap-2">
        {multiline ? (
          <textarea
            readOnly
            aria-label={label}
            value={value}
            rows={value.split("\n").length}
            onFocus={(e) => e.currentTarget.select()}
            className={`${shared} resize-none overflow-x-auto py-2 whitespace-pre`}
          />
        ) : (
          <input readOnly aria-label={label} value={value} onFocus={(e) => e.currentTarget.select()} className={shared} />
        )}
        <button
          type="button"
          className="btn-secondary self-start"
          onClick={() => navigator.clipboard.writeText(value).then(() => setCopied(true))}
        >
          {copied ? <Check aria-hidden className="size-4" /> : <Copy aria-hidden className="size-4" />}
          {copied ? "Copied" : "Copy"}
          <span className="sr-only"> {label}</span>
        </button>
      </div>
      <p role="status" className="sr-only">
        {copied ? `${label} copied` : ""}
      </p>
    </div>
  );
}

export function UberConnectForm() {
  const [result, action, pending] = useActionState<ConnectResult, FormData>(connectUberEats, null);
  return (
    <form action={action} className="grid gap-3">
      <div className="flex flex-wrap items-end gap-3">
        <label className="grid min-w-[14rem] flex-1 gap-1.5 text-sm font-medium">
          Store ID
          <input name="store_id" required maxLength={200} autoComplete="off" className="field font-mono text-sm" />
        </label>
        <button type="submit" disabled={pending} className="btn-primary">
          <Plug aria-hidden className="size-4" />
          {pending ? "Connecting…" : "Connect store"}
        </button>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" name="auto_accept" defaultChecked className="size-4" />
        Accept new orders automatically
      </label>
      {result?.error && <Problem text={result.error} />}
    </form>
  );
}

export function AutoAccept({ id, checked }: { id: string; checked: boolean }) {
  const [pending, start] = useTransition();
  const [error, setError] = useState<string | null>(null);
  // Shows the new value at once; falls back to the server value if the save fails.
  const [shown, setShown] = useOptimistic(checked);
  return (
    <div className="grid gap-2">
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          className="size-4"
          checked={shown}
          disabled={pending}
          onChange={(e) => {
            const next = e.currentTarget.checked;
            start(async () => {
              setShown(next);
              setError(await setAutoAccept(id, next));
            });
          }}
        />
        Accept new orders automatically
      </label>
      {error && <Problem text={error} />}
    </div>
  );
}

export function DisconnectButton({ id, name, warning, onDone }: { id: string; name: string; warning: string; onDone?: () => void }) {
  const [pending, start] = useTransition();
  const [error, setError] = useState<string | null>(null);
  return (
    <div className="grid justify-items-start gap-2">
      <button
        type="button"
        disabled={pending}
        className="btn-secondary min-h-9 text-sm"
        onClick={() => {
          if (confirm(`Disconnect ${name}? ${warning}`)) {
            start(async () => {
              const failed = await disconnect(id);
              setError(failed);
              if (!failed) onDone?.();
            });
          }
        }}
      >
        {pending ? "Disconnecting…" : "Disconnect"}
        <span className="sr-only"> {name}</span>
      </button>
      {error && <Problem text={error} />}
    </div>
  );
}

/** A signed test order to paste into a terminal. The signature is the lowercase hex
 * HMAC-SHA256 of the exact body, keyed with the secret. */
function curlExample(url: string, secret: string) {
  return [
    `SECRET='${secret}'`,
    `BODY='{"order_id":"web-1042","version":1,"placed_at":"2026-11-29T18:05:00Z","items":[{"name":"Butter Chicken","quantity":2,"unit_price_cents":1799}]}'`,
    `SIG=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$SECRET" | sed 's/^.* //')`,
    `curl -X POST '${url}' \\`,
    `  -H 'Content-Type: application/json' -H "X-DineOS-Signature: $SIG" -d "$BODY"`,
  ].join("\n");
}

/** Pickup webhook: turn on, show the secret once, rotate. The secret lives only in this
 * component's state: reload the page and it is gone (the API never lists it). */
export function PickupSetup({ id, url }: { id: string | null; url: string }) {
  const [fresh, setFresh] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, start] = useTransition();

  function run(call: () => Promise<SecretResult>) {
    setError(null);
    start(async () => {
      const result = await call();
      if (result?.error) setError(result.error);
      else if (result?.secret) setFresh(result.secret);
      else setError("Already on. Use Rotate secret to get a new one.");
    });
  }

  return (
    <div className="grid gap-4">
      <CopyField label="Webhook URL" value={url} />
      {id === null ? (
        <div>
          <button type="button" disabled={pending} className="btn-primary" onClick={() => run(enablePickup)}>
            <KeyRound aria-hidden className="size-4" />
            {pending ? "Turning on…" : "Turn on and make a secret"}
          </button>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            disabled={pending}
            className="btn-secondary"
            onClick={() => {
              if (confirm("Rotate the secret? The old one stops working at once, so update whatever signs your orders.")) {
                run(() => rotatePickupSecret(id));
              }
            }}
          >
            <RefreshCw aria-hidden className="size-4" />
            {pending ? "Rotating…" : "Rotate secret"}
          </button>
          <DisconnectButton
            id={id}
            name="pickup orders"
            warning="Orders your system posts are refused until you turn it on again."
            onDone={() => setFresh(null)}
          />
        </div>
      )}
      {error && <Problem text={error} />}
      {fresh && (
        <div className="grid gap-3 rounded-md border border-line bg-surface-sunken p-3">
          <p className="text-sm font-medium">Copy the secret now. It is shown only this once.</p>
          <CopyField label="Signing secret" value={fresh} />
          <CopyField label="Test with curl" value={curlExample(url, fresh)} multiline />
        </div>
      )}
      {id !== null && !fresh && (
        <CopyField label="Test with curl (replace the secret on the first line)" value={curlExample(url, "<your secret>")} multiline />
      )}
    </div>
  );
}
