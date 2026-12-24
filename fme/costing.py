"""Recipe costs. Decimal throughout; only the final total is rounded, half-up."""
from decimal import ROUND_HALF_UP, Decimal

# A dough ball is 60% flour by weight; the rest is mostly water.
FLOUR_SHARE = Decimal("0.60")
# Ingredients the app treats specially, by name.
FLOUR, YEAST, CHEESE = "High-gluten flour", "Yeast, oil, salt", "Mozzarella"

OUNCES = {"oz": Decimal(1), "lb": Decimal(16)}


def round_half_up(value, places):
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _check_units(line):
    unit = line.ingredient.unit
    if line.unit != unit and (line.unit not in OUNCES or unit not in OUNCES):
        raise ValueError(f"Can't convert {line.unit} to {unit} for {line.ingredient.name}")


def portion_in_stock_units(line):
    """The portion in the ingredient's own unit, such as 0.75 lb for 12 oz."""
    _check_units(line)
    if line.unit == line.ingredient.unit:
        return line.portion
    return line.portion * OUNCES[line.unit] / OUNCES[line.ingredient.unit]


def line_cost(line):
    """Unrounded dollars for one recipe line."""
    ingredient = line.ingredient
    portion, pack = line.portion, ingredient.pack_size
    _check_units(line)
    if line.unit != ingredient.unit:
        portion, pack = portion * OUNCES[line.unit], pack * OUNCES[ingredient.unit]
    # Divide last, so a repeating decimal can't nudge the total.
    return portion * ingredient.pack_price_cents / (pack * 100)


def exact_cost(recipe):
    """Unrounded cost of one pie, for adding up many pies."""
    if not recipe.lines:
        raise ValueError(f"{recipe.name} has no recipe lines")
    return sum((line_cost(line) for line in recipe.lines), Decimal(0))


def recipe_cost(recipe):
    """Food and box cost of one pie, in dollars."""
    return round_half_up(exact_cost(recipe), 2)


def food_cost_pct(menu_item):
    """Cost as a percentage of the menu price, from the unrounded cost."""
    if menu_item.price_cents <= 0:
        raise ValueError(f"{menu_item.name} needs a menu price above zero")
    return round_half_up(exact_cost(menu_item.recipe) * 10000 / menu_item.price_cents, 1)


def dough_cost(recipe):
    """Unrounded cost of one dough ball."""
    return sum((line_cost(line) for line in recipe.lines if line.ingredient.name in (FLOUR, YEAST)), Decimal(0))
