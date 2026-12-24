"""Dough plan, Inventory, and Recipes & costs."""
from datetime import date

from flask import flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select

from fme import deals as deal_rules
from fme import dough as dough_rules
from fme import inventory as stock_rules
from fme.costing import FLOUR, FLOUR_SHARE, YEAST, food_cost_pct, recipe_cost
from fme.events import closed_between
from fme.forecast import LEARNING_WEEKS, Choice, latest_tests, learning
from fme.models import SIZES, DailySale, DoughBatch, Ingredient, MenuItem, Recipe
from fme.security import record_audit
from fme.shop import Problem, shop_today
from fme.web import forms
from fme.web.auth import role_required
from fme.web.pages import bp
from fme.web.today_data import whole_dollars


# ---------- Dough ----------

def dough_page(**_):
    today = shop_today(g.db)
    batches = [(batch, dough_rules.freshness(batch, today)) for batch in dough_rules.open_batches(g.db)]
    plan = dough_rules.dough_plan(g.db, today)
    return render_template("dough.html", plan=plan, batches=batches,
                           sizes=[size for size in SIZES if size in plan.weights],
                           learning=learning(g.db, today), needed_weeks=LEARNING_WEEKS, tests=latest_tests(g.db),
                           label=lambda test: Choice(test.method, test.top_down).label)


@bp.get("/dough")
@role_required("manager")
def dough():
    return dough_page()


@bp.post("/dough/batches")
@role_required("manager")
@forms.or_show(dough_page)
def dough_made():
    dough_rules.log_batch(g.db, shop_today(g.db), request.form.get("size"), forms.whole("balls", "the number of balls"))
    g.db.commit()
    flash("Saved tonight's dough.")
    return redirect(url_for("pages.dough"))


@bp.post("/dough/batches/<int:batch_id>/left")
@role_required("manager")
@forms.or_show(dough_page)
def dough_left(batch_id):
    dough_rules.set_left(forms.find(DoughBatch, batch_id), forms.whole("left", "how many are left"))
    g.db.commit()
    return redirect(url_for("pages.dough"))


@bp.post("/dough/batches/<int:batch_id>/toss")
@role_required("manager")
@forms.or_show(dough_page)
def dough_toss(batch_id):
    batch = forms.find(DoughBatch, batch_id)
    dough_rules.toss(batch, shop_today(g.db))
    g.db.commit()
    flash(f"Recorded {batch.balls_tossed} tossed.")
    return redirect(url_for("pages.dough"))


# ---------- Inventory ----------

def menu():
    return g.db.scalars(select(MenuItem).where(MenuItem.active).order_by(MenuItem.id)).all()


def inventory_page(**_):
    today = shop_today(g.db)
    try:
        sales_day = min(date.fromisoformat(request.values.get("sold_on", "")), today)
    except ValueError:
        sales_day = today
    ingredients = g.db.scalars(select(Ingredient).where(Ingredient.name != YEAST).order_by(Ingredient.id))
    sold = g.db.scalars(select(DailySale).where(DailySale.sold_on == sales_day))
    return render_template(
        "inventory.html", today=today, sales_day=sales_day, menu=menu(),
        stock=[stock_rules.on_hand(g.db, ingredient, today) for ingredient in ingredients],
        sold={sale.menu_item_id: sale.quantity for sale in sold},
        closed=closed_between(g.db, sales_day, sales_day).get(sales_day),
        deals=deal_rules.deals_by_day(g.db, sales_day, sales_day).get(sales_day, []),
        deals_sold=deal_rules.deal_sales(g.db, sales_day), cheese=stock_rules.cheese_check(g.db, today),
        dollars=whole_dollars)


@bp.get("/inventory")
@role_required("manager")
def inventory():
    return inventory_page()


@bp.post("/inventory/counts")
@role_required("manager")
@forms.or_show(inventory_page)
def save_counts():
    counts = {}
    for ingredient in g.db.scalars(select(Ingredient)):
        quantity = forms.number(f"count_{ingredient.id}", f"{ingredient.name} count", required=False)
        if quantity is not None:
            counts[ingredient.id] = quantity
    stock_rules.save_counts(g.db, forms.day("counted_on", "the count date"), counts, shop_today(g.db))
    g.db.commit()
    flash("Counts saved.")
    return redirect(url_for("pages.inventory"))


@bp.post("/inventory/sales")
@role_required("manager")
@forms.or_show(inventory_page)
def save_sales():
    sold = {}
    for item in menu():
        quantity = forms.whole(f"sold_{item.id}", f"{item.name} sold", required=False)
        if quantity is not None:
            sold[item.id] = quantity
    day = forms.day("sold_on", "the sales date")
    deals = {}
    for deal in deal_rules.deals_by_day(g.db, day, day).get(day, []):
        quantity = forms.whole(f"deal_{deal.id}", f"{deal.title} sold", required=False)
        if quantity is not None:
            deals[deal.id] = quantity
    stock_rules.save_sales(g.db, day, sold, shop_today(g.db), deals)
    g.db.commit()
    flash(f"Pies sold saved for {forms.show_day(day)}.")
    return redirect(url_for("pages.inventory", sold_on=day))


# ---------- Recipes ----------

@bp.get("/recipes")
@role_required("manager")
def recipes():
    pies = [(item, recipe_cost(item.recipe), food_cost_pct(item)) for item in menu()]
    ingredients = g.db.scalars(select(Ingredient).order_by(Ingredient.id)).all()
    return render_template("recipes.html", pies=pies, ingredients=ingredients)


def editable(line):
    """Flour follows the dough ball's weight, and every pie has one box and one ball's yeast."""
    return line.ingredient.name != FLOUR and line.unit != "each"


def recipe_page(item_id):
    item = forms.find(MenuItem, item_id)
    return render_template("recipe_edit.html", item=item, cost=recipe_cost(item.recipe), percent=food_cost_pct(item),
                           lines=[line for line in item.recipe.lines if editable(line)])


@bp.get("/recipes/<int:item_id>")
@role_required("manager")
def recipe(item_id):
    return recipe_page(item_id)


@bp.post("/recipes/<int:item_id>")
@role_required("manager")
@forms.or_show(recipe_page)
def save_recipe(item_id):
    item = forms.find(MenuItem, item_id)
    price = forms.cents("price", "the menu price")
    dough_oz = forms.number("dough_ball_oz", "the dough ball weight")
    if not price or not dough_oz:
        raise Problem("The price and dough ball weight must be above zero.")
    for line in item.recipe.lines:
        if editable(line):
            line.portion = forms.number(f"portion_{line.id}", f"{line.ingredient.name} portion")
            if not line.portion:
                raise Problem("Portions must be above zero.")
    if dough_oz != item.recipe.dough_ball_oz:
        # One dough ball per size, so the planner knows what to make.
        for same_size in g.db.scalars(select(Recipe).where(Recipe.size == item.recipe.size)):
            same_size.dough_ball_oz = dough_oz
            for line in same_size.lines:
                if line.ingredient.name == FLOUR:
                    line.portion, line.unit = dough_oz * FLOUR_SHARE, "oz"
    if price != item.price_cents:
        record_audit(g.db, current_user.id, "menu_price_changed", menu_item_id=item.id,
                     from_cents=item.price_cents, to_cents=price)
        item.price_cents = price
    g.db.commit()
    flash(f"{item.name} saved.")
    return redirect(url_for("pages.recipes"))
