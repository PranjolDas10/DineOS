"use client";

import { useState, useTransition } from "react";
import Link from "@/components/link";
import { useRouter } from "next/navigation";
import { CircleAlert } from "lucide-react";

import { toast } from "@/components/toast";

import type { Schemas } from "@/lib/api";
import { AREAS, type Area, type SaveError } from "@/lib/inventory";

import { createIngredient, updateIngredient } from "./actions";

type Ingredient = Schemas["IngredientOut"];
type Unit = Ingredient["base_unit"];

const UNITS: { id: Unit; label: string; hint: string }[] = [
  { id: "g", label: "Grams (g)", hint: "Weighed: 1000 g is 1 kg" },
  { id: "ml", label: "Millilitres (ml)", hint: "Poured: 1000 ml is 1 L" },
  { id: "each", label: "Each", hint: "Counted: eggs, naan, limes" },
];

const toNumber = (text: string) => (text.trim() === "" ? null : Number(text));

/** Create or edit one ingredient. Quantities are in the base unit, which is fixed once prices
 * and recipes use it. The parent keys this form by version, so a Reload after a 412 (someone
 * saved first) remounts it with the fresh row. */
export function IngredientForm({ ingredient, suppliers }: { ingredient: Ingredient | null; suppliers: Schemas["SupplierOut"][] }) {
  const router = useRouter();
  const [name, setName] = useState(ingredient?.name ?? "");
  const [unit, setUnit] = useState<Unit>(ingredient?.base_unit ?? "g");
  const [area, setArea] = useState<Area>(ingredient?.storage_area ?? "other");
  const [supplier, setSupplier] = useState(ingredient?.default_supplier_id ?? "");
  const [par, setPar] = useState(ingredient?.par_level == null ? "" : String(Number(ingredient.par_level)));
  const [reorder, setReorder] = useState(ingredient?.reorder_point == null ? "" : String(Number(ingredient.reorder_point)));
  const [error, setError] = useState<SaveError | null>(null);
  const [confirmArchive, setConfirmArchive] = useState(false);
  const [pending, startTransition] = useTransition();

  const archived = Boolean(ingredient?.archived_at);
  const lowerThanPar = par !== "" && reorder !== "" && Number(reorder) > Number(par);
  const unitLabel = unit === "each" ? "each" : unit;

  function run(action: () => Promise<SaveError | null>, done: string) {
    startTransition(async () => {
      const failed = await action();
      if (failed) return setError(failed);
      toast(done);
      router.push("/ingredients");
    });
  }
  function save(e: React.FormEvent) {
    e.preventDefault();
    const fields = {
      name: name.trim(),
      storage_area: area,
      default_supplier_id: supplier || null,
      par_level: toNumber(par),
      reorder_point: toNumber(reorder),
    };
    run(() => (ingredient ? updateIngredient(ingredient.id, ingredient.version, fields) : createIngredient({ ...fields, base_unit: unit })), ingredient ? "Ingredient saved" : `${fields.name} added`);
  }

  return (
    <form onSubmit={save} className="panel grid gap-5 p-6">
      {archived && (
        <p className="rounded-md bg-surface-sunken p-3 text-fg-muted">
          This ingredient is archived. It is hidden from lists, stock and purchase orders; recipes that use it still cost it.
        </p>
      )}
      <label className="grid gap-1.5 text-sm font-medium">
        Name
        <input required className="field" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
      </label>

      <div className="grid gap-5 sm:grid-cols-2">
        <label className="grid gap-1.5 text-sm font-medium">
          Unit
          {ingredient ? (
            <span className="field flex items-center bg-surface-sunken text-fg-muted">{UNITS.find((u) => u.id === unit)?.label}</span>
          ) : (
            <select className="field" value={unit} onChange={(e) => setUnit(e.target.value as Unit)} aria-describedby="unit-hint">
              {UNITS.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.label}
                </option>
              ))}
            </select>
          )}
          <span id="unit-hint" className="text-sm font-normal text-fg-muted">
            {ingredient ? "Fixed: prices and recipes are measured in it." : UNITS.find((u) => u.id === unit)?.hint}
          </span>
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          Storage area
          <select className="field" value={area} onChange={(e) => setArea(e.target.value as Area)} aria-describedby="area-hint">
            {AREAS.map((a) => (
              <option key={a.id} value={a.id}>
                {a.label}
              </option>
            ))}
          </select>
          <span id="area-hint" className="text-sm font-normal text-fg-muted">
            The phone groups the count by it.
          </span>
        </label>
      </div>

      <label className="grid gap-1.5 text-sm font-medium">
        Supplier
        <select className="field" value={supplier} onChange={(e) => setSupplier(e.target.value)}>
          <option value="">None</option>
          {suppliers.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
              {s.archived_at ? " (archived)" : ""}
            </option>
          ))}
        </select>
      </label>

      <div className="grid gap-5 sm:grid-cols-2">
        <label className="grid gap-1.5 text-sm font-medium">
          Par level <span className="text-sm font-normal text-fg-muted">({unitLabel}) what a full shelf holds</span>
          <input type="number" inputMode="decimal" min={0} step="any" className="field tabular-nums" value={par} onChange={(e) => setPar(e.target.value)} />
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          Reorder point <span className="text-sm font-normal text-fg-muted">({unitLabel}) order when below this</span>
          <input
            type="number"
            inputMode="decimal"
            min={0}
            step="any"
            className="field tabular-nums"
            value={reorder}
            onChange={(e) => setReorder(e.target.value)}
            aria-describedby={lowerThanPar ? "reorder-warning" : undefined}
          />
        </label>
      </div>
      {lowerThanPar && (
        <p id="reorder-warning" className="-mt-2 text-sm text-warn">
          The reorder point is above the par level, so this would always show as low.
        </p>
      )}

      {error && (
        <div role="alert" className="grid gap-2 rounded-md bg-danger-bg p-3 text-danger">
          <p className="flex gap-2">
            <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0" />
            {error.message}
          </p>
          {error.conflict && (
            <button type="button" onClick={() => router.refresh()} className="btn-secondary justify-self-start">
              Reload
            </button>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-3">
        {ingredient && (
          <button
            type="button"
            disabled={pending}
            onClick={() => (archived || confirmArchive ? run(() => updateIngredient(ingredient.id, ingredient.version, { archived: !archived }), archived ? "Ingredient restored" : "Ingredient archived") : setConfirmArchive(true))}
            className={`min-h-10 cursor-pointer rounded-md px-3 font-medium transition-colors ${archived ? "text-fg hover:bg-surface-sunken" : "text-danger hover:bg-danger-bg"}`}
          >
            {archived ? "Restore" : confirmArchive ? "Yes, archive it" : "Archive"}
          </button>
        )}
        <span className="flex-1" />
        <Link href="/ingredients" className="btn-secondary">
          Cancel
        </Link>
        <button type="submit" disabled={pending || !name.trim()} className="btn-primary">
          {pending ? "Saving…" : ingredient ? "Save changes" : "Add ingredient"}
        </button>
      </div>
      {confirmArchive && !archived && (
        <p className="-mt-3 text-sm text-fg-muted">Archived ingredients leave lists, stock and purchase orders. Recipes that use it keep costing it, and you can restore it later.</p>
      )}
    </form>
  );
}
