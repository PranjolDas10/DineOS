"use client";

import { useTransition } from "react";
import { X } from "lucide-react";

import { dismissFirstRun } from "./first-run-actions";

export function DismissButton() {
  const [pending, start] = useTransition();
  return (
    <button type="button" disabled={pending} onClick={() => start(() => dismissFirstRun())} className="btn-secondary min-h-9 text-sm">
      <X aria-hidden className="size-4" />
      Hide this list
    </button>
  );
}
