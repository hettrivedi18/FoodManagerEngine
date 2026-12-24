"""The public deals feed, for a shop's own website. Anyone can read it, so it holds nothing private."""
from decimal import Decimal

from flask import Blueprint, abort, jsonify
from flask_limiter.util import get_remote_address
from limits import parse

from fme.db import shop_session
from fme.deals import live_deals, pies
from fme.forecast import WEEKDAYS
from fme.shop import find_shop, shop_today
from fme.web.auth import engine, public, take

bp = Blueprint("public", __name__)
PER_MINUTE = parse("60 per minute")


@bp.get("/r/<slug>/deals.json")
@public
def deals_json(slug):
    if not take(PER_MINUTE, "deals-feed", get_remote_address()):
        abort(429, "Too many requests. Try again in a minute.")
    shop = find_shop(engine(), slug)
    if shop is None:
        abort(404)
    with shop_session(engine(), shop.id) as session:
        reply = jsonify(shop=shop.name, deals=[{
            "title": deal.title,
            "price": f"{Decimal(deal.price_cents) / 100:.2f}",
            "currency": "USD",
            "pies": [{"name": item.name, "quantity": quantity} for item, quantity in pies(session, deal)],
            "days": [WEEKDAYS[day] for day in deal.weekdays],
            "ends_on": deal.ends_on.isoformat(),
        } for deal in live_deals(session, shop_today(session))])
    reply.headers["Access-Control-Allow-Origin"] = "*"  # the shop's website is another site
    return reply
