"use client";

import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { CircleAlert, CircleCheck, CircleHelp, FileUp } from "lucide-react";

import { uuidv7 } from "@/lib/uuid";

import { importStatus, presignImport, registerImport, type ImportState } from "./actions";

type Progress =
  | { step: "idle" }
  | { step: "uploading"; pct: number }
  | { step: "reading" }
  | { step: "done"; result: ImportState }
  | { step: "error"; message: string };

const POLL_MS = 1000;
const POLL_TRIES = 90;

/** PUT with upload progress (fetch can't report it). Content-Type must match what the URL was
 * signed for. A network error with no status is almost always storage refusing the browser's
 * origin (CORS), so say that. */
function put(url: string, file: File, onProgress: (pct: number) => void) {
  return new Promise<void>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", url);
    xhr.setRequestHeader("Content-Type", "text/csv");
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(Math.round((e.loaded / e.total) * 100));
    xhr.onload = () => (xhr.status < 300 ? resolve() : reject(new Error(`Storage refused the file (${xhr.status}). Try again.`)));
    xhr.onerror = () =>
      reject(new Error("Couldn't reach file storage from this page. Try again; if it keeps happening, tell whoever runs your DineOS server that uploads from this site are blocked."));
    xhr.send(file);
  });
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** The sales export from the till, uploaded from the browser straight to storage (the API
 * never carries the file), then imported in the background by the worker. */
export function CsvUpload({ unmatched }: { unmatched: number }) {
  const router = useRouter();
  const input = useRef<HTMLInputElement>(null);
  const [progress, setProgress] = useState<Progress>({ step: "idle" });
  const total = progress.step === "done" ? progress.result.ordersNew + progress.result.ordersUpdated + progress.result.duplicates : 0;
  const busy = progress.step === "uploading" || progress.step === "reading";

  async function run(file: File) {
    try {
      setProgress({ step: "uploading", pct: 0 });
      const signed = await presignImport();
      if ("error" in signed) throw new Error(signed.error);
      await put(signed.uploadUrl, file, (pct) => setProgress({ step: "uploading", pct }));

      setProgress({ step: "reading" });
      const registered = await registerImport(uuidv7(), signed.objectKey);
      if ("error" in registered) throw new Error(registered.error);
      let result = registered;
      for (let i = 0; result.status === "uploaded" && i < POLL_TRIES; i++) {
        await sleep(POLL_MS);
        const next = await importStatus(registered.id);
        if ("error" in next) throw new Error(next.error);
        result = next;
      }
      if (result.status === "uploaded") {
        throw new Error("Still reading the file. It will show under Latest imports when it is done.");
      }
      setProgress({ step: "done", result });
      if (input.current) input.current.value = "";
      router.refresh(); // orders, the unmatched list and Latest imports
    } catch (e) {
      setProgress({ step: "error", message: e instanceof Error ? e.message : "The upload failed. Try again." });
    }
  }

  return (
    <section id="import" aria-labelledby="import-heading" className="panel scroll-mt-6 grid gap-4 p-5">
      <div>
        <h2 id="import-heading" className="font-semibold">
          Import a sales export
        </h2>
        <p className="max-w-[65ch] text-sm text-fg-muted">
          Export your sales from the till as a CSV and add it here. Importing the same file twice changes nothing, so it is safe to re-upload.
        </p>
      </div>
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          const file = input.current?.files?.[0];
          if (file && !busy) void run(file);
        }}
      >
        <label className="grid min-w-[14rem] flex-1 gap-1.5 text-sm font-medium">
          CSV file
          <input ref={input} type="file" name="file" accept=".csv,text/csv" required disabled={busy} className="field py-1.5 text-sm font-normal file:mr-3 file:rounded file:border-0 file:bg-surface-sunken file:px-2 file:py-1 file:font-medium" />
        </label>
        <button type="submit" disabled={busy} className="btn-primary">
          <FileUp aria-hidden className="size-4" />
          {busy ? "Importing…" : "Import"}
        </button>
      </form>

      <div role="status" aria-live="polite" className="grid gap-2 empty:hidden">
        {progress.step === "uploading" && (
          <label className="grid gap-1 text-sm">
            Uploading {progress.pct}%
            <progress value={progress.pct} max={100} className="h-1.5 w-full" />
          </label>
        )}
        {progress.step === "reading" && <p className="text-sm text-fg-muted">Uploaded. Reading the file…</p>}
        {progress.step === "done" && progress.result.status === "imported" && (
          <div className="grid gap-2 rounded-md bg-ok-bg p-3 text-sm text-ok">
            <p className="flex gap-2 font-medium">
              <CircleCheck aria-hidden className="mt-0.5 size-4 shrink-0" />
              Imported {total} {total === 1 ? "order" : "orders"}.
            </p>
            <ul className="grid gap-0.5 pl-6 tabular-nums">
              <li>{progress.result.ordersNew} new</li>
              <li>{progress.result.ordersUpdated} corrected</li>
              <li>{progress.result.duplicates} already here</li>
            </ul>
          </div>
        )}
        {progress.step === "done" && progress.result.status === "failed" && (
          <div className="grid gap-1 rounded-md bg-danger-bg p-3 text-sm text-danger">
            <p className="flex gap-2 font-medium">
              <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
              Couldn&apos;t import this file. Nothing was added.
            </p>
            <p className="pl-6 whitespace-pre-line">{progress.result.reason}</p>
          </div>
        )}
        {progress.step === "error" && (
          <p role="alert" className="flex gap-2 rounded-md bg-danger-bg p-3 text-sm text-danger">
            <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
            {progress.message}
          </p>
        )}
        {progress.step === "done" && progress.result.status === "imported" && unmatched > 0 && (
          <p className="flex gap-2 rounded-md bg-warn-bg p-3 text-sm text-warn">
            <CircleHelp aria-hidden className="mt-0.5 size-4 shrink-0" />
            <span>
              {unmatched === 1 ? "1 item" : `${unmatched} items`} sold in the last 28 days {unmatched === 1 ? "isn't" : "aren't"} on the menu.{" "}
              <a href="#unmatched" className="link">
                Review {unmatched === 1 ? "it" : "them"} and add to the menu
              </a>
              .
            </span>
          </p>
        )}
      </div>

      <details className="text-sm">
        <summary className="cursor-pointer font-medium">What the file needs</summary>
        <p className="mt-2 max-w-[65ch] text-fg-muted">
          One row per item sold, with a header row. Required columns: <code>order_id</code>, <code>placed_at</code>, <code>channel</code>, <code>item</code>,{" "}
          <code>quantity</code>, <code>line_total</code>. Optional: <code>unit_price</code>, <code>tax</code>, <code>tip</code>. Rows with the same{" "}
          <code>order_id</code> are one order.
        </p>
      </details>
    </section>
  );
}
