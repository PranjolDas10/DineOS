"use client";

import { useId, useRef } from "react";
import { X } from "lucide-react";

/** A photo-proof thumbnail that opens full size in a modal dialog. A native <dialog> gives the
 * focus trap, Escape to close and focus back on the thumbnail; clicking the backdrop closes it. */
export function PhotoProof({ url, item, caption }: { url: string; item: string; caption: string }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  return (
    <>
      <button
        type="button"
        onClick={() => dialog.current?.showModal()}
        className="shrink-0 cursor-pointer rounded-md"
        aria-label={`Show photo proof for ${item}`}
      >
        {/* eslint-disable-next-line @next/next/no-img-element -- short-lived presigned URL, not optimizable */}
        <img src={url} alt="" loading="lazy" className="size-11 rounded-md border border-line object-cover" />
      </button>
      <dialog
        ref={dialog}
        aria-labelledby={titleId}
        onClick={(e) => e.target === dialog.current && dialog.current?.close()}
        className="m-auto w-[min(40rem,calc(100vw-2rem))] rounded-lg border border-line bg-surface p-0 text-fg shadow-pop"
      >
        <div className="grid gap-3 p-4">
          <div className="flex items-start justify-between gap-3">
            <div>
              <h2 id={titleId} className="font-semibold">
                {item}
              </h2>
              <p className="text-sm text-fg-muted">{caption}</p>
            </div>
            <form method="dialog">
              <button className="btn-secondary min-h-9 text-sm">
                <X aria-hidden className="size-4" />
                Close
              </button>
            </form>
          </div>
          {/* eslint-disable-next-line @next/next/no-img-element -- short-lived presigned URL */}
          <img src={url} alt={`Photo proof: ${item}. ${caption}`} loading="lazy" className="max-h-[70vh] w-full rounded-md object-contain" />
        </div>
      </dialog>
    </>
  );
}
