"use client";

import { useId, useState } from "react";
import { Plus } from "lucide-react";

import type { Base } from "@/lib/recipe";

export type Item = { id: string; kind: "ingredient" | "recipe"; name: string; unit: Base };

const SHOWN = 8;

/** Type to find an ingredient or a sub-recipe; when nothing matches exactly, the last choice
 * makes it ("Add “Cumin”"). A plain ARIA combobox: arrow keys, Enter, Escape. */
export function ItemPicker({
  label,
  items,
  selected,
  onPick,
  onCreate,
  autoFocus,
}: {
  label: string;
  items: Item[];
  selected: Item | null;
  onPick: (item: Item) => void;
  onCreate: (name: string) => void;
  autoFocus?: boolean;
}) {
  const id = useId();
  const [text, setText] = useState(selected?.name ?? "");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1); // -1: nothing highlighted, so Enter on a filled row changes nothing
  // A choice made elsewhere (the new-ingredient dialog fills this row) shows its name here.
  const [shownId, setShownId] = useState(selected?.id);
  if (selected?.id !== shownId) {
    setShownId(selected?.id);
    setText(selected?.name ?? "");
  }

  const query = text.trim().toLowerCase();
  const typing = open && query !== "" && query !== selected?.name.toLowerCase();
  const matches = (query === "" || !typing ? items : items.filter((i) => i.name.toLowerCase().includes(query)))
    .toSorted((a, b) => Number(b.name.toLowerCase().startsWith(query)) - Number(a.name.toLowerCase().startsWith(query)))
    .slice(0, SHOWN);
  const canCreate = typing && !items.some((i) => i.kind === "ingredient" && i.name.toLowerCase() === query);
  const count = matches.length + (canCreate ? 1 : 0);

  function choose(index: number) {
    setOpen(false);
    if (index < 0) return;
    if (index < matches.length) {
      setText(matches[index].name);
      onPick(matches[index]);
    } else {
      onCreate(text.trim());
    }
  }

  return (
    <div className="relative min-w-0">
      <input
        role="combobox"
        aria-label={label}
        aria-expanded={open && count > 0}
        aria-controls={open && count > 0 ? `${id}-list` : undefined}
        aria-activedescendant={open && count > 0 ? `${id}-${active}` : undefined}
        aria-autocomplete="list"
        autoComplete="off"
        autoFocus={autoFocus}
        placeholder="Search ingredients and recipes"
        className="field w-full"
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          setOpen(true);
          setActive(0);
        }}
        onFocus={(e) => {
          setOpen(true);
          setActive(-1);
          e.target.select();
        }}
        onBlur={() => {
          setOpen(false);
          setText(selected?.name ?? ""); // typed but not chosen: it is not in the recipe, so don't show it
        }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault();
            setOpen(true);
            setActive((a) => (!count ? -1 : e.key === "ArrowDown" ? (a + 1) % count : a <= 0 ? count - 1 : a - 1));
          } else if (e.key === "Enter" && open && count > 0 && active >= 0) {
            e.preventDefault();
            choose(Math.min(active, count - 1));
          } else if (e.key === "Escape" && open) {
            e.stopPropagation(); // closes the list, not the dialog around it
            setOpen(false);
          }
        }}
      />
      {open && count > 0 && (
        <ul
          id={`${id}-list`}
          role="listbox"
          aria-label={`${label} choices`}
          className="absolute z-20 mt-1 max-h-72 w-full min-w-56 overflow-auto rounded-md border border-line bg-surface py-1 shadow-pop"
        >
          {matches.map((item, i) => (
            <li
              key={item.id}
              id={`${id}-${i}`}
              role="option"
              aria-selected={i === active}
              onMouseDown={(e) => {
                e.preventDefault();
                choose(i);
              }}
              onMouseEnter={() => setActive(i)}
              className={`flex min-h-10 cursor-pointer items-center justify-between gap-3 px-3 ${i === active ? "bg-surface-sunken" : ""}`}
            >
              <span className="truncate">{item.name}</span>
              <span className="shrink-0 text-sm text-fg-muted">{item.kind === "recipe" ? `Recipe, per ${item.unit}` : item.unit}</span>
            </li>
          ))}
          {canCreate && (
            <li
              id={`${id}-${matches.length}`}
              role="option"
              aria-selected={active === matches.length}
              onMouseDown={(e) => {
                e.preventDefault();
                choose(matches.length);
              }}
              onMouseEnter={() => setActive(matches.length)}
              className={`flex min-h-10 cursor-pointer items-center gap-2 border-t border-line px-3 font-medium ${active === matches.length ? "bg-surface-sunken" : ""}`}
            >
              <Plus aria-hidden className="size-4 shrink-0" />
              <span className="truncate">Add ingredient “{text.trim()}”</span>
            </li>
          )}
        </ul>
      )}
    </div>
  );
}
