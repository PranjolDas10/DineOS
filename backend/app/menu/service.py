from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud
from app.api import Problem
from app.inventory import service as inventory
from app.menu.costing import (
    Line,
    RecipeCost,
    cost_drivers,
    cost_recipes,
    ingredient_quantities,
    line_unit_cost,
)
from app.menu.matrix import Dish, classify
from app.menu.models import MenuItem, Recipe, RecipeLine
from app.money import cents, percent


async def get_lines(session: AsyncSession, recipe_id: UUID) -> tuple[Recipe, Sequence[RecipeLine]]:
    recipe = await crud.get_or_404(session, Recipe, recipe_id)
    stmt = select(RecipeLine).where(RecipeLine.recipe_id == recipe_id).order_by(RecipeLine.id)
    return recipe, (await session.scalars(stmt)).all()


async def replace_lines(
    session: AsyncSession, recipe_id: UUID, version: int, lines: list[dict[str, Any]]
) -> tuple[Recipe, Sequence[RecipeLine]]:
    """Replace a recipe's lines as one unit. Bumping the recipe version first row-locks the recipe,
    so concurrent edits of the same recipe serialize and the loser gets 412."""
    recipe = await crud.update_versioned(session, Recipe, recipe_id, version, {})
    await session.execute(delete(RecipeLine).where(RecipeLine.recipe_id == recipe_id))
    if not lines:
        return recipe, []
    rows = [{**line, "recipe_id": recipe_id} for line in lines]
    return recipe, (await session.scalars(insert(RecipeLine).returning(RecipeLine), rows)).all()


async def _graph(session: AsyncSession) -> tuple[dict[UUID, Decimal], dict[UUID, list[Line]]]:
    """The tenant's whole recipe graph: yields and lines (2 queries)."""
    # ponytail: loads every recipe even for one; restrict to the subtree if menus get huge.
    yields = {rid: y for rid, y in await session.execute(select(Recipe.id, Recipe.yield_qty))}
    lines: dict[UUID, list[Line]] = defaultdict(list)
    rl = RecipeLine
    stmt = select(rl.recipe_id, rl.ingredient_id, rl.sub_recipe_id, rl.qty).order_by(rl.id)
    for recipe_id, ingredient_id, sub_recipe_id, qty in await session.execute(stmt):
        lines[recipe_id].append(Line(ingredient_id, sub_recipe_id, qty))
    return yields, lines


async def _cost_all(
    session: AsyncSession,
) -> tuple[dict[UUID, RecipeCost], dict[UUID, list[Line]], dict[UUID, Decimal]]:
    """Load the recipe graph and latest prices (3 queries), then cost it in memory."""
    yields, lines = await _graph(session)
    unit_costs = await inventory.latest_unit_costs(session)
    return cost_recipes(yields, lines, unit_costs), lines, unit_costs


async def recipe_cost(session: AsyncSession, recipe_id: UUID) -> dict[str, Any]:
    costs, lines, unit_costs = await _cost_all(session)
    if recipe_id not in costs:
        raise Problem(404, "Recipe not found.")
    breakdown = []
    for line in lines[recipe_id]:
        unit = line_unit_cost(line, unit_costs, costs)
        line_cost = None if unit is None else line.qty * unit
        breakdown.append({**vars(line), "cost_cents": cents(line_cost)})
    cost = costs[recipe_id]
    per_unit = cost.per_unit
    return {
        "recipe_id": recipe_id,
        "total_cents": cents(cost.total),
        # Per gram/ml costs are fractions of a cent, so keep 4 decimals here.
        "per_unit_cents": None if per_unit is None else per_unit.quantize(Decimal("0.0001")),
        "unpriced_ingredient_ids": sorted(cost.unpriced),
        "empty_recipe_ids": sorted(cost.empty),
        "lines": breakdown,
    }


def _loops_back(graph: Mapping[UUID, Sequence[Line]], start: UUID) -> bool:
    """Does any sub-recipe path from `start` lead back to it?"""
    seen: set[UUID] = set()
    stack = [line.sub_recipe_id for line in graph[start] if line.sub_recipe_id]
    while stack:
        node = stack.pop()
        if node == start:
            return True
        if node not in seen:
            seen.add(node)
            stack += [line.sub_recipe_id for line in graph.get(node, ()) if line.sub_recipe_id]
    return False


async def preview_cost(
    session: AsyncSession, recipe_id: UUID | None, yield_qty: Decimal, lines: list[dict[str, Any]]
) -> dict[str, Any]:
    """Cost a recipe that is still being typed, with the real prices and the real graph, so the
    editor shows the number the saved recipe will have. Nothing is written."""
    yields, graph = await _graph(session)
    draft = recipe_id or uuid4()  # never stored
    parsed = [Line(x["ingredient_id"], x["sub_recipe_id"], x["qty"]) for x in lines]
    if any((x.ingredient_id is None) == (x.sub_recipe_id is None) for x in parsed):
        raise Problem(422, "Each line needs exactly one ingredient or recipe.")
    if any(x.sub_recipe_id is not None and x.sub_recipe_id not in yields for x in parsed):
        raise Problem(404, "A recipe in this list doesn't exist.")
    yields[draft], graph[draft] = yield_qty, parsed
    if _loops_back(graph, draft):  # same sentence as the recipe_lines_no_cycle trigger
        raise Problem(409, "A recipe can't use itself, directly or through sub-recipes.")
    unit_costs = await inventory.latest_unit_costs(session)
    costs = cost_recipes(yields, graph, unit_costs)
    line_costs = [
        cents(None if (u := line_unit_cost(x, unit_costs, costs)) is None else x.qty * u)
        for x in parsed
    ]
    cost = costs[draft]
    return {
        "total_cents": cents(cost.total),
        "per_unit_cents": None
        if cost.per_unit is None
        else cost.per_unit.quantize(Decimal("0.0001")),
        "unpriced_ingredient_ids": sorted(cost.unpriced),
        "line_costs": line_costs,
    }


async def food_cost_report(session: AsyncSession) -> list[dict[str, Any]]:
    """Every menu item with cost, margin and food cost %. Unknown cost stays null, never 0."""
    # ponytail: unpaginated; a menu is ~100 items. Cursor-paginate if that stops being true.
    costs, _, _ = await _cost_all(session)
    report = []
    for item in await session.scalars(select(MenuItem).order_by(MenuItem.name)):
        recipe = costs.get(item.recipe_id) if item.recipe_id else None
        per_unit = recipe.per_unit if recipe else None
        cost = None if per_unit is None else item.portion_qty * per_unit
        cost_cents = cents(cost)
        report.append(
            {
                "menu_item_id": item.id,
                "name": item.name,
                "category": item.category,
                "recipe_id": item.recipe_id,
                "price_cents": item.price_cents,
                "cost_cents": cost_cents,
                # Rounded cost + margin always add up to the price the owner sees.
                "margin_cents": None if cost_cents is None else item.price_cents - cost_cents,
                "food_cost_pct": percent(cost, item.price_cents),
                "unpriced_ingredient_ids": sorted(recipe.unpriced) if recipe else [],
                "empty_recipe_ids": sorted(recipe.empty) if recipe else [],
            }
        )
    return report


async def dish_cost(session: AsyncSession, item_id: UUID) -> dict[str, Any]:
    """One plate of a menu item, flattened to raw ingredients: how much of each, what it costs
    and its share of the plate. An ingredient is listed once per route into the dish (directly,
    or inside each sub-recipe the dish's own recipe uses), so the owner sees where it comes
    from. Unpriced ingredients stay in the list with a null cost: they are what to fix."""
    item = await crud.get_or_404(session, MenuItem, item_id)
    yields, lines = await _graph(session)
    unit_costs = await inventory.latest_unit_costs(session)
    recipe = cost_recipes(yields, lines, unit_costs).get(item.recipe_id) if item.recipe_id else None
    per_unit = recipe.per_unit if recipe else None
    cost = None if per_unit is None else item.portion_qty * per_unit
    cost_cents = cents(cost)
    names = {rid: name for rid, name in await session.execute(select(Recipe.id, Recipe.name))}

    # (ingredient, sub-recipe it arrives in or None) -> quantity in one plate.
    plate: dict[tuple[UUID, UUID | None], Decimal] = defaultdict(Decimal)
    if item.recipe_id:
        flat = ingredient_quantities(yields, lines)
        scale = item.portion_qty / yields[item.recipe_id]
        for line in lines[item.recipe_id]:
            if line.ingredient_id is not None:
                plate[line.ingredient_id, None] += line.qty * scale
            else:
                assert line.sub_recipe_id is not None
                for ingredient_id, qty in flat[line.sub_recipe_id].items():
                    plate[ingredient_id, line.sub_recipe_id] += line.qty * qty * scale

    labels = await inventory.ingredient_labels(session)
    priced: list[tuple[Decimal | None, dict[str, Any]]] = []
    for (ingredient_id, via), qty in plate.items():
        unit = unit_costs.get(ingredient_id)
        exact = None if unit is None else qty * unit
        row = {
            "ingredient_id": ingredient_id,
            "name": labels[ingredient_id][0],
            "base_unit": labels[ingredient_id][1],
            "via": names[via] if via else None,
            "qty": qty.quantize(Decimal("0.01")),
            # Per gram/ml prices are fractions of a cent, so keep 4 decimals.
            "unit_cents": None if unit is None else unit.quantize(Decimal("0.0001")),
            "cost_cents": cents(exact),
            # Share of the exact plate cost, so the shares add up to 100.
            "share_pct": (exact * 100 / cost).quantize(Decimal("0.1"))
            if exact is not None and cost
            else None,
        }
        priced.append((exact, row))
    # Unpriced first (the thing to fix), then the most expensive.
    priced.sort(key=lambda p: (p[0] is not None, -(p[0] or 0), p[1]["name"]))
    return {
        "menu_item_id": item.id,
        "name": item.name,
        "price_cents": item.price_cents,
        "recipe_name": names[item.recipe_id] if item.recipe_id else None,
        "cost_cents": cost_cents,
        # Rounded cost + margin always add up to the price the owner sees.
        "margin_cents": None if cost_cents is None else item.price_cents - cost_cents,
        "food_cost_pct": percent(cost, item.price_cents),
        "empty_recipes": sorted(names[r] for r in recipe.empty) if recipe else [],
        "ingredients": [row for _, row in priced],
    }


async def menu_item_ids_by_name(session: AsyncSession, names: set[str]) -> dict[str, UUID]:
    """Map sold item names (as the POS prints them) to menu items, case-insensitively.
    Names without a match are simply absent: those sales stay unmapped until the owner
    adds or renames the menu item."""
    if not names:
        return {}
    lowered = {n.lower() for n in names}
    rows = await session.execute(
        select(MenuItem.name, MenuItem.id).where(func.lower(MenuItem.name).in_(lowered))
    )
    return {name.lower(): item_id for name, item_id in rows}


async def portion_costs(session: AsyncSession) -> dict[UUID, Decimal | None]:
    """Exact food cost (cents) of one sale of each menu item, at today's prices; None if
    unknown. The ledger snapshots this when it posts a sale, so later price changes never
    rewrite the cost of past sales."""
    costs, _, _ = await _cost_all(session)
    result: dict[UUID, Decimal | None] = {}
    for item in await session.scalars(select(MenuItem)):
        recipe = costs.get(item.recipe_id) if item.recipe_id else None
        per_unit = recipe.per_unit if recipe else None
        result[item.id] = None if per_unit is None else item.portion_qty * per_unit
    return result


async def ingredient_usage(
    session: AsyncSession, sold: Sequence[tuple[UUID, Decimal]]
) -> dict[UUID, Decimal]:
    """Raw ingredients that (menu item, quantity sold) pairs use in theory, from the recipes
    flattened through sub-recipes. Items without a recipe use nothing we can know."""
    if not sold:
        return {}
    yields, lines = await _graph(session)
    flat = ingredient_quantities(yields, lines)
    items = await session.execute(select(MenuItem.id, MenuItem.recipe_id, MenuItem.portion_qty))
    portions = {item_id: (recipe_id, qty) for item_id, recipe_id, qty in items}
    usage: dict[UUID, Decimal] = defaultdict(Decimal)
    for item_id, quantity in sold:
        recipe_id, portion_qty = portions.get(item_id, (None, Decimal(0)))
        for ingredient_id, per_unit in flat.get(recipe_id, {}).items() if recipe_id else ():
            usage[ingredient_id] += quantity * portion_qty * per_unit
    return dict(usage)


async def menu_item_names(session: AsyncSession) -> dict[UUID, str]:
    return {
        item_id: name for item_id, name in await session.execute(select(MenuItem.id, MenuItem.name))
    }


def _change_pct(was: Decimal, now: Decimal) -> Decimal | None:
    """Percent change to one decimal; None from a free ingredient (no percentage of zero)."""
    return ((now - was) * 100 / was).quantize(Decimal("0.1")) if was else None


async def margin_watch(
    session: AsyncSession, since: datetime, days: int, units_sold: Mapping[UUID, Decimal]
) -> dict[str, Any]:
    """What ingredient price changes since `since` did to each dish: cost and food cost %
    then and now, which ingredients drove it, and what it costs per week at the pace the dish
    sold over those days. The recipes are today's in both columns, so the difference is prices
    alone. Dishes whose cost was unknown then or is unknown now are left out."""
    yields, lines = await _graph(session)
    before = await inventory.latest_unit_costs(session, as_of=since)
    after = await inventory.latest_unit_costs(session)
    was, now = cost_recipes(yields, lines, before), cost_recipes(yields, lines, after)
    drivers = cost_drivers(yields, lines, before, after)
    labels = await inventory.ingredient_labels(session)

    dishes = []
    affected: dict[UUID, int] = defaultdict(int)
    for item in await session.scalars(select(MenuItem).order_by(MenuItem.name)):
        moved = drivers.get(item.recipe_id) if item.recipe_id else None
        if not moved or item.recipe_id is None:
            continue
        per_before, per_after = was[item.recipe_id].per_unit, now[item.recipe_id].per_unit
        if per_before is None or per_after is None:
            continue
        cost_before, cost_after = item.portion_qty * per_before, item.portion_qty * per_after
        sold = units_sold.get(item.id, Decimal(0))
        for ingredient_id in moved:
            affected[ingredient_id] += 1
        dishes.append(
            {
                "menu_item_id": item.id,
                "name": item.name,
                "price_cents": item.price_cents,
                "cost_before_cents": cents(cost_before),
                "cost_after_cents": cents(cost_after),
                "food_cost_pct_before": percent(cost_before, item.price_cents),
                "food_cost_pct_after": percent(cost_after, item.price_cents),
                "units_sold": sold,
                # Exact change x plates sold, scaled to a week, rounded once.
                "weekly_impact_cents": cents((cost_after - cost_before) * sold * 7 / days),
                # Biggest mover first, ordered by the exact change before rounding.
                "drivers": [
                    {
                        "ingredient_id": ingredient_id,
                        "name": labels[ingredient_id][0],
                        "delta_cents": cents(item.portion_qty * delta),
                    }
                    for ingredient_id, delta in sorted(moved.items(), key=lambda m: -abs(m[1]))
                ],
            }
        )
    return {
        "days": days,
        "weekly_impact_cents": sum(d["weekly_impact_cents"] for d in dishes),
        "ingredients": sorted(
            (
                {
                    "ingredient_id": ingredient_id,
                    "name": labels[ingredient_id][0],
                    "base_unit": labels[ingredient_id][1],
                    # Per gram/ml prices are fractions of a cent, so keep 4 decimals.
                    "unit_cents_before": before[ingredient_id].quantize(Decimal("0.0001")),
                    "unit_cents_after": price.quantize(Decimal("0.0001")),
                    "change_pct": _change_pct(before[ingredient_id], price),
                    "dishes_affected": affected[ingredient_id],
                }
                for ingredient_id, price in after.items()
                if before.get(ingredient_id, price) != price
            ),
            key=lambda i: -abs(i["change_pct"] or 0),
        ),
        "dishes": sorted(dishes, key=lambda d: -d["weekly_impact_cents"]),
    }


async def menu_matrix(
    session: AsyncSession, days: int, units_sold: Mapping[UUID, Decimal]
) -> dict[str, Any]:
    """Every dish placed by plates sold and margin per plate. Dishes without a known cost
    can't be placed (their margin is unknown, never assumed) and come back with kind null."""
    report = await food_cost_report(session)
    placed = [
        Dish(
            i["menu_item_id"],
            units_sold.get(i["menu_item_id"], Decimal(0)),
            Decimal(i["margin_cents"]),
        )
        for i in report
        if i["margin_cents"] is not None
    ]
    matrix = classify(placed) if placed else None
    return {
        "days": days,
        "popularity_bar": matrix and matrix.popularity_bar.quantize(Decimal("0.1")),
        "margin_bar_cents": matrix and cents(matrix.margin_bar),
        "dishes": [
            {
                "menu_item_id": i["menu_item_id"],
                "name": i["name"],
                "units_sold": units_sold.get(i["menu_item_id"], Decimal(0)),
                "margin_cents": i["margin_cents"],
                "kind": matrix.kinds.get(i["menu_item_id"]) if matrix else None,
            }
            for i in report
        ],
    }
