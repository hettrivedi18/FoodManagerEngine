"""Recipe costs. Decimal throughout; only the final total is rounded, half-up."""
from decimal import ROUND_HALF_UP, Decimal

OUNCES = {"oz": Decimal(1), "lb": Decimal(16)}


def round_half_up(value, places):
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def line_cost(line):
    """Unrounded dollars for one recipe line."""
    ingredient = line.ingredient
    portion, pack = line.portion, ingredient.pack_size
    if line.unit != ingredient.unit:
        if line.unit not in OUNCES or ingredient.unit not in OUNCES:
            raise ValueError(f"Can't convert {line.unit} to {ingredient.unit} for {ingredient.name}")
        portion, pack = portion * OUNCES[line.unit], pack * OUNCES[ingredient.unit]
    # Divide last, so a repeating decimal can't nudge the total.
    return portion * ingredient.pack_price_cents / (pack * 100)


def _exact_cost(recipe):
    if not recipe.lines:
        raise ValueError(f"{recipe.name} has no recipe lines")
    return sum((line_cost(line) for line in recipe.lines), Decimal(0))


def recipe_cost(recipe):
    """Food and box cost of one pie, in dollars."""
    return round_half_up(_exact_cost(recipe), 2)


def food_cost_pct(menu_item):
    """Cost as a percentage of the menu price, from the unrounded cost."""
    if menu_item.price_cents <= 0:
        raise ValueError(f"{menu_item.name} needs a menu price above zero")
    return round_half_up(_exact_cost(menu_item.recipe) * 10000 / menu_item.price_cents, 1)
