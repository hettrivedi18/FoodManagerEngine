"""Deals: drafts, the profit check, and going live."""
from datetime import timedelta

from flask import current_app, flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select

from fme import deals as deal_rules
from fme.forecast import WEEKDAYS
from fme.models import Deal, Restaurant
from fme.shop import shop_today
from fme.web import forms
from fme.web.auth import role_required
from fme.web.kitchen import menu
from fme.web.pages import bp


def day_names(deal):
    return "Every day" if len(deal.weekdays) == 7 else ", ".join(WEEKDAYS[day][:3] for day in deal.weekdays)


def embed_snippet():
    slug = g.db.scalar(select(Restaurant.slug))
    return (f'<script src="{current_app.config["BASE_URL"]}{url_for("static", filename="js/deals-embed.js")}" '
            f'data-shop="{slug}" async></script>')


def deals_page(**_):
    today = shop_today(g.db)
    groups = {"live": [], "coming": [], "draft": [], "ended": []}
    for deal in g.db.scalars(select(Deal).order_by(Deal.ends_on.desc(), Deal.id.desc())):
        groups[deal_rules.state(deal, today)].append((deal, deal_rules.profit(g.db, deal)))
    groups["ended"] = groups["ended"][:20]
    return render_template(
        "deals.html", groups=groups, day_names=day_names, snippet=embed_snippet(), week_sold={
            deal.id: deal_rules.orders_sold(g.db, deal, today - timedelta(days=6), today)
            for deal, _ in groups["live"]})


@bp.get("/deals")
@role_required("manager")
def deals():
    return deals_page()


def deal_form(deal_id=None):
    deal, today = forms.find(Deal, deal_id) if deal_id is not None else None, shop_today(g.db)
    if deal and deal.status != "draft":
        return redirect(url_for("pages.deal", deal_id=deal.id))
    values = {"title": "", "price": "", "starts_on": today, "ends_on": today + timedelta(days=7)}
    counts, weekdays = {}, set(range(7))
    if deal:
        values = {"title": deal.title, "price": f"{deal.price_cents / 100:.2f}",
                  "starts_on": deal.starts_on, "ends_on": deal.ends_on}
        counts = {line["menu_item_id"]: line["quantity"] for line in deal.items}
        weekdays = set(deal.weekdays)
    if request.method == "POST":
        values.update({name: request.form.get(name, "") for name in values})
        counts = {item.id: request.form.get(f"pies_{item.id}", "") for item in menu()}
        weekdays = {day for day in range(7) if f"weekday_{day}" in request.form}
    return render_template("deal_edit.html", deal=deal, values=values, counts=counts, chosen=weekdays, menu=menu(), today=today,
                           weekdays=WEEKDAYS)


@bp.get("/deals/new")
@role_required("manager")
def new_deal():
    return deal_form()


@bp.get("/deals/<int:deal_id>/edit")
@role_required("manager")
def edit_deal(deal_id):
    return deal_form(deal_id)


def save_form(deal):
    counts = {item.id: forms.whole(f"pies_{item.id}", f"{item.name} pies", required=False) or 0 for item in menu()}
    saved = deal_rules.save_deal(
        g.db, deal, forms.text("title", 120), counts, forms.cents("price", "the deal price"),
        forms.day("starts_on", "a first day"), forms.day("ends_on", "a last day"),
        [day for day in range(7) if f"weekday_{day}" in request.form], shop_today(g.db))
    g.db.commit()
    return redirect(url_for("pages.deal", deal_id=saved.id))


@bp.post("/deals/new")
@role_required("manager")
@forms.or_show(deal_form)
def create_deal():
    return save_form(None)


@bp.post("/deals/<int:deal_id>/edit")
@role_required("manager")
@forms.or_show(deal_form)
def save_deal(deal_id):
    return save_form(forms.find(Deal, deal_id))


def deal_page(deal_id):
    """The profit check, with Go live under it."""
    deal, today = forms.find(Deal, deal_id), shop_today(g.db)
    return render_template(
        "deal.html", deal=deal, check=deal_rules.profit(g.db, deal), pies=deal_rules.pies(g.db, deal),
        state=deal_rules.state(deal, today), day_names=day_names,
        sold=deal_rules.orders_sold(g.db, deal, deal.starts_on, today))


@bp.get("/deals/<int:deal_id>")
@role_required("manager")
def deal(deal_id):
    return deal_page(deal_id)


@bp.post("/deals/<int:deal_id>/live")
@role_required("manager")
@forms.or_show(deal_page)
def deal_go_live(deal_id):
    found = forms.find(Deal, deal_id)
    deal_rules.go_live(g.db, found, request.form.get("checked"), current_user.id, shop_today(g.db))
    g.db.commit()
    flash("The deal is live. The forecast and your website feed use it now." if found.starts_on <= shop_today(g.db)
          else f"The deal goes live on {forms.show_day(found.starts_on)}. The forecast uses it now.")
    return redirect(url_for("pages.deals"))


@bp.post("/deals/<int:deal_id>/end")
@role_required("manager")
@forms.or_show(deal_page)
def deal_end(deal_id):
    deal_rules.end_deal(g.db, forms.find(Deal, deal_id), current_user.id, shop_today(g.db))
    g.db.commit()
    flash("The deal is off.")
    return redirect(url_for("pages.deals"))


@bp.post("/deals/<int:deal_id>/delete")
@role_required("manager")
@forms.or_show(deal_page)
def deal_delete(deal_id):
    deal_rules.delete_draft(g.db, forms.find(Deal, deal_id))
    g.db.commit()
    flash("Draft deleted.")
    return redirect(url_for("pages.deals"))
