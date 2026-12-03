"use client";

import { useEffect, useSyncExternalStore } from "react";
import { CircleCheck } from "lucide-react";

// One message at a time, named after what just happened ("Ingredient added"). A module-level
// store, so a form can call toast() and then navigate: the Toaster lives in the layout and
// survives the page change.
let current: { id: number; text: string } | null = null;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

export function toast(text: string) {
  current = { id: (current?.id ?? 0) + 1, text };
  emit();
}

export function Toaster() {
  const shown = useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => current,
    () => null,
  );
  useEffect(() => {
    if (!shown) return;
    const timer = setTimeout(() => {
      if (current?.id !== shown.id) return;
      current = null;
      emit();
    }, 4000);
    return () => clearTimeout(timer);
  }, [shown]);
  // Above the phone tab bar, bottom-centre; bottom-right on a laptop. The live region is always
  // in the page so screen readers announce each new message. aria-live without role="status", so
  // a page's own status line stays the one status on the page.
  return (
    <div aria-live="polite" className="pointer-events-none fixed inset-x-4 bottom-[calc(4.5rem+env(safe-area-inset-bottom))] z-40 flex justify-center lg:inset-x-auto lg:right-6 lg:bottom-6">
      {shown && (
        <p key={shown.id} className="toast flex items-center gap-2 rounded-lg bg-primary px-4 py-3 text-sm font-medium text-on-primary shadow-pop">
          <CircleCheck aria-hidden className="size-4 shrink-0" />
          {shown.text}
        </p>
      )}
    </div>
  );
}
