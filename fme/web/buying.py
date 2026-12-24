"""Orders and Bills."""
from flask import flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select

from fme import bills as bill_rules
from fme import orders as order_rules
from fme.models import Bill, Ingredient, Order, Supplier
from fme.shop import Problem, shop_today
from fme.web import forms
from fme.web.auth import role_required
from fme.web.pages import bp


def suppliers():
    return g.db.scalars(select(Supplier).order_by(Supplier.name)).all()


def ingredients():
    return g.db.scalars(select(Ingredient).order_by(Ingredient.id)).all()


def chosen(model, field, label):
    """The row picked in a form's menu."""
    value = request.form.get(field, "")
    row = g.db.get(model, int(value)) if value.isascii() and value.isdigit() and len(value) < 10 else None
    if row is None:
        raise Problem(f"Choose {label}.")
    return row


# ---------- Orders ----------

def orders_page(**_):
    rows = g.db.scalars(select(Order).order_by(Order.id.desc())).all()
    return render_template(
        "orders.html", suppliers=suppliers(), steps=order_rules.STEPS, total=order_rules.total_cents,
        current=[order for order in rows if order.status != "received"],
        past=[order for order in rows if order.status == "received"][:20])


def order_page(order_id):
    return render_template("order.html", order=forms.find(Order, order_id), steps=order_rules.STEPS,
                           total=order_rules.total_cents, ingredients=ingredients())


@bp.get("/orders")
@role_required("manager")
def orders():
    return orders_page()


@bp.post("/orders")
@role_required("manager")
@forms.or_show(orders_page)
def new_order():
    order = order_rules.create_order(g.db, chosen(Supplier, "supplier_id", "a supplier").id,
                                     forms.day("needed_on", "a date", required=False))
    g.db.commit()
    return redirect(url_for("pages.order", order_id=order.id))


@bp.post("/orders/suppliers")
@role_required("manager")
@forms.or_show(orders_page)
def new_supplier():
    name = forms.text("name", 120)
    if not name:
        raise Problem("Enter the supplier's name.")
    if g.db.scalar(select(Supplier.id).where(Supplier.name == name)):
        raise Problem(f"{name} is already saved.")
    g.db.add(Supplier(name=name, email=forms.text("email", 254) or None, phone=forms.text("phone", 40) or None))
    g.db.commit()
    flash(f"{name} added.")
    return redirect(url_for("pages.orders"))


@bp.post("/orders/add")
@role_required("manager")
@forms.or_show(orders_page)
def add_to_order():
    """The "Add to order" buttons on Today and Dough plan."""
    ingredient = chosen(Ingredient, "ingredient_id", "an ingredient")
    order = order_rules.add_to_draft(g.db, ingredient, forms.whole("packs", "how many packs"))
    g.db.commit()
    flash(f"{ingredient.name} is on this draft. Check it, then approve.")
    return redirect(url_for("pages.order", order_id=order.id))


@bp.get("/orders/<int:order_id>")
@role_required("manager")
def order(order_id):
    return order_page(order_id)


@bp.post("/orders/<int:order_id>/lines")
@role_required("manager")
@forms.or_show(order_page)
def order_line(order_id):
    order_rules.set_line(g.db, forms.find(Order, order_id), chosen(Ingredient, "ingredient_id", "an ingredient"),
                         forms.whole("packs", "how many packs"))
    g.db.commit()
    return redirect(url_for("pages.order", order_id=order_id))


@bp.post("/orders/<int:order_id>/advance")
@role_required("manager")
@forms.or_show(order_page)
def advance_order(order_id):
    order, to = forms.find(Order, order_id), request.form.get("to")
    arrived = {line.id: forms.whole(f"arrived_{line.id}", f"{line.ingredient.name} packs")
               for line in order.lines} if to == "received" else None
    order_rules.advance(g.db, order, to, current_user.id, shop_today(g.db), arrived)
    g.db.commit()
    flash(f"Order marked {to}.")
    return redirect(url_for("pages.order", order_id=order_id))


@bp.post("/orders/<int:order_id>/delete")
@role_required("manager")
@forms.or_show(order_page)
def delete_order(order_id):
    order_rules.delete_draft(g.db, forms.find(Order, order_id))
    g.db.commit()
    flash("Draft deleted.")
    return redirect(url_for("pages.orders"))


# ---------- Bills ----------

def bills_page(**_):
    today = shop_today(g.db)
    rows = [(bill, bill_rules.status(bill, today))
            for bill in g.db.scalars(select(Bill).order_by(Bill.due_on, Bill.id))]
    return render_template(
        "bills.html", unpaid=[row for row in rows if row[1] != "paid"],
        paid=sorted((row for row in rows if row[1] == "paid"), key=lambda row: row[0].paid_on, reverse=True)[:20])


def new_bill_page(**_):
    """An empty form, one filled in from ?order=, or what was typed if there was a problem."""
    values = dict(request.form)
    order = g.db.get(Order, request.args.get("order", type=int) or 0)
    if order and not values:
        values = {"supplier_id": str(order.supplier_id), "order_id": str(order.id),
                  "total": f"{order_rules.total_cents(order) / 100:.2f}"}
        for line in order.lines:
            packs = line.packs if line.packs_received is None else line.packs_received
            if packs:
                values[f"packs_{line.ingredient_id}"] = packs
                values[f"price_{line.ingredient_id}"] = f"{line.pack_price_cents / 100:.2f}"
    return render_template("bill_new.html", values=values, suppliers=suppliers(), ingredients=ingredients(),
                           today=shop_today(g.db))


@bp.get("/bills")
@role_required("manager")
def bills():
    return bills_page()


@bp.get("/bills/new")
@role_required("manager")
def new_bill():
    return new_bill_page()


@bp.post("/bills/new")
@role_required("manager")
@forms.or_show(new_bill_page)
def save_bill():
    lines = []
    for item in ingredients():
        packs = forms.whole(f"packs_{item.id}", f"{item.name} packs", required=False)
        if packs:
            lines.append(bill_rules.Line(
                item, packs, forms.number(f"size_{item.id}", f"{item.name} pack size", required=False) or item.pack_size,
                forms.cents(f"price_{item.id}", f"the price per pack for {item.name}")))
    _, changed = bill_rules.save_bill(
        g.db, current_user.id, shop_today(g.db), chosen(Supplier, "supplier_id", "a supplier").id,
        forms.cents("total", "the bill's total"), forms.day("billed_on", "the bill date"),
        due_on=forms.day("due_on", "a due date", required=False), number=forms.text("number", 60) or None,
        order_id=chosen(Order, "order_id", "an order").id if request.form.get("order_id") else None, lines=lines)
    g.db.commit()
    flash("Bill saved." + (f" New prices: {', '.join(item.name for item in changed)}." if changed else ""))
    return redirect(url_for("pages.bills"))


@bp.post("/bills/<int:bill_id>/paid")
@role_required("manager")
@forms.or_show(bills_page)
def pay_bill(bill_id):
    bill_rules.mark_paid(forms.find(Bill, bill_id), shop_today(g.db))
    g.db.commit()
    flash("Bill marked paid.")
    return redirect(url_for("pages.bills"))
