"""Create Pizzo, the demo pizza shop. All people and sales are made up.

    python -m fme.seed                         # 120 days of sales ending yesterday
    python -m fme.seed --reset                 # replace Pizzo's data
    python -m fme.seed --end-date 2026-12-22   # repeatable: same date, same data
    python -m fme.seed --demo                  # the demo story: it is always 9:05 AM on Friday, Nov 20, 2026
"""
import argparse
import random
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import delete, select

from fme.costing import CHEESE, FLOUR, FLOUR_SHARE, YEAST
from fme.db import admin_session, make_engine, shop_session
from fme.events import HOLIDAYS_FOR
from fme.forecast import retrain
from fme.inventory import find_ingredient, packs_to_order, recipe_use
from fme.models import (
    Availability, Base, Bill, BillLine, ClosedDay, Complaint, DailySale, Deal, DealSale, DoughBatch, Event, Goal, Ingredient,
    InventoryCount, MenuItem, Order, OrderLine, PriceHistory, Recipe, RecipeLine, Restaurant,
    RestaurantSettings, Schedule, Shift, ShopOwned, StaffingRule, StaffProfile, Supplier, User,
)
from fme.morning import run_morning_check
from fme.ny_rules import install
from fme.requests import ask_pay_advance, ask_time_off, call_in_sick
from fme.schedule import monday_of
from fme.shop import to_utc

SLUG = "pizzo"
SEED = 42
HISTORY_DAYS = 120
# The last 120 days may not include a Super Bowl, so the two weeks around the
# most recent one are always added.
SUPER_BOWL_BLOCK = (date(2026, 2, 2), date(2026, 2, 15))

# --demo: tonight's dough is for Sunday's Bills game. In UTC; Buffalo is 5 hours behind.
DEMO_NOW = datetime(2026, 11, 20, 14, 5)

# Placeholder: Erie County, NY rate. Left unconfirmed so the manager must check it.
PLACEHOLDER_TAX_RATE = Decimal("0.0875")

MANAGER = "Maria Russo"
STAFF = [  # name, job, hourly wage in cents. Priya is 17.
    ("Sam Rivera", "dough_maker", 1900),
    ("Jo Kowalski", "pizza_maker", 1850),
    ("Dee Carter", "oven", 1800),
    ("Priya Nair", "cashier", 1650),
    ("Marcus Lee", "driver", 1650),
    ("Ana Lopez", "dishwasher", 1600),
]
MINORS = {"Priya Nair"}
ALSO_JOBS = {"Sam Rivera": ["oven"]}

PAST_WEEKS = 4
SHIFTS = [  # name, weekdays (0 = Monday), start hour, end hour, unpaid break in minutes
    ("Maria Russo", (0, 1, 2, 4, 5), 10, 17, 30),
    ("Sam Rivera", (1, 2, 3, 4, 5), 8, 14, 0),
    ("Jo Kowalski", (2, 3, 4, 5, 6), 15, 22, 45),
    ("Dee Carter", (1, 3, 4, 5, 6), 14, 22, 45),
    ("Priya Nair", (1, 3), 17, 21, 0),
    ("Priya Nair", (4,), 16, 22, 0),
    ("Priya Nair", (5,), 12, 20, 30),
    ("Marcus Lee", (2, 3, 4, 5, 6), 16, 22, 0),
    ("Ana Lopez", (3, 4, 5, 6), 17, 22, 0),
]
# Only in next week's draft: overtime for Marcus, a long day for Ana, and an open shift.
NEXT_WEEK = [("Marcus Lee", (0, 1), 16, 22, 0), ("Ana Lopez", (4,), 10, 14, 0), (None, (5,), 17, 22, 0)]
AVAILABILITY = [  # name, weekdays, first and last hour. The others haven't set theirs.
    ("Sam Rivera", (1, 2, 3, 4, 5), 8, 22),
    ("Jo Kowalski", (2, 3, 4, 5, 6), 12, 23),
    ("Priya Nair", (1, 3, 4), 16, 22),
    ("Priya Nair", (5, 6), 10, 22),
]

INGREDIENTS = [  # name, unit, pack label, pack size, pack price in cents
    (FLOUR, "lb", "50 lb bag", "50", 2400),
    ("Pizza sauce", "oz", "#10 can (105 oz)", "105", 700),
    (CHEESE, "lb", "4 x 5 lb bags", "20", 5200),
    ("Pepperoni", "lb", "25 lb case", "25", 9500),
    ("Chicken wings", "lb", "40 lb case", "40", 11200),
    (YEAST, "each", "per dough ball", "1", 5),
    ("Large box", "each", "50 bundle", "50", 2750),
    ("Medium box", "each", "50 bundle", "50", 2000),
]

PIES = [  # name, size, dough oz, sauce oz, mozzarella oz, pepperoni oz, menu price in cents, usual sales
    ("Large cheese", "large", 22, 6, 12, 0, 1799, 34),
    ("Large pepperoni", "large", 22, 6, 12, 3, 1999, 42),
    ("Medium cheese", "medium", 13, 4, 7, 0, 1399, 15),
    ("Medium pepperoni", "medium", 13, 4, 7, 2, 1549, 18),
]

WEEKDAY_FACTOR = [0.75, 0.80, 0.85, 0.95, 1.50, 1.45, 1.05]  # Monday first

# (date, name, kind, large pie factor, medium pie factor). Holidays only shape the sales here:
# the app gets them from fme/events.py.
# Bills home dates: https://www.buffalobills.com/news/buffalo-bills-schedule-2026
# The final home game (Jets) had no date when this was written.
EVENTS = [
    (date(2026, 2, 8), "Super Bowl LX", "game", 2.2, 1.6),
    (date(2026, 2, 14), "Valentine's Day", "holiday", 1.0, 1.25),
    (date(2026, 9, 7), "Labor Day", "holiday", 0.8, 0.8),
    (date(2026, 9, 17), "Bills home game vs. Lions", "game", 1.4, 1.15),
    (date(2026, 9, 27), "Bills home game vs. Chargers", "game", 1.4, 1.15),
    (date(2026, 10, 4), "Bills home game vs. Patriots", "game", 1.4, 1.15),
    (date(2026, 10, 31), "Halloween", "holiday", 1.35, 1.25),
    (date(2026, 11, 1), "Bills home game vs. Ravens", "game", 1.4, 1.15),
    (date(2026, 11, 22), "Bills home game vs. Dolphins", "game", 1.4, 1.15),
    (date(2026, 11, 25), "Thanksgiving Eve", "custom", 1.5, 1.3),
    (date(2026, 11, 26), "Thanksgiving", "holiday", 0.4, 0.4),
    (date(2026, 11, 26), "Bills home game vs. Chiefs", "game", 1.4, 1.15),
    (date(2026, 12, 19), "Bills home game vs. Bears", "game", 1.4, 1.15),
    (date(2026, 12, 24), "Christmas Eve", "holiday", 0.7, 0.7),
    (date(2026, 12, 25), "Christmas Day", "holiday", 0.3, 0.3),
    (date(2026, 12, 31), "New Year's Eve", "holiday", 1.5, 1.3),
    (date(2027, 1, 1), "New Year's Day", "holiday", 1.1, 1.1),
    (date(2027, 2, 14), "Super Bowl LXI", "game", 2.2, 1.6),
]

DEALS = [  # title, pie, quantity, price in cents, weekday, first and last day before the end date, sales factor
    ("Medium Monday: 2 medium cheese for $22", "Medium cheese", 2, 2200, 0, 90, 63, 1.8),
    ("Tuesday large cheese for $14.99", "Large cheese", 1, 1499, 1, 48, 21, 1.5),
]

# The demo's live deal, from 5 days before the demo date to that Sunday, with orders sold per day so far.
DEMO_DEAL = ("Family night: 2 large cheese for $28", "Large cheese", 2, 2800, (6, 5, 7, 6, 8))
DEMO_LIFT = 1.25
DEAL_SHARE = 0.6  # of a past deal's pies on its days, how many were sold as the deal

STAFFING = [("pizza_maker", 1, 200), ("oven", 1, 130), ("driver", 1, 60)]  # job, at least, pies per person

# Counted after closing on the last day of sales. Mozzarella is worked out in _fill_kitchen.
COUNTS = [(FLOUR, 61), ("Pizza sauce", 2600), ("Pepperoni", 50), ("Chicken wings", 40),
          ("Large box", 420), ("Medium box", 210)]
CHEESE_OVER_LB = 18  # used beyond the recipes in the last 7 days

COMPLAINTS = [  # days before the end date, time, kind, channel, note
    (0, time(20, 40), "cold", "delivery_app", "Large pepperoni arrived cold."),
    (1, time(21, 15), "cold", "delivery_app", None),
    (3, time(20, 10), "cold", "delivery_app", "Driver had four stops."),
    (3, time(18, 30), "wrong_order", "phone", "Got cheese, ordered pepperoni."),
]

GOALS = [("sales", "day", "2000"), ("food_cost_pct", "day", "26"),
         ("labor_cost_pct", "week", "28"), ("waste", "week", "50")]


def sales_dates(end_date):
    days = {end_date - timedelta(days=n) for n in range(HISTORY_DAYS)}
    first, last = SUPER_BOWL_BLOCK
    while first <= min(last, end_date):
        days.add(first)
        first += timedelta(days=1)
    return sorted(days)


def pies_sold(day, pie, size, usual, end_date, demo=False):
    factor = WEEKDAY_FACTOR[day.weekday()]
    for event_date, _, _, large, medium in EVENTS:
        if event_date == day:
            factor *= large if size == "large" else medium
    for _, deal_pie, _, _, weekday, first, last, boost in DEALS:
        if pie == deal_pie and day.weekday() == weekday and last <= (end_date - day).days <= first:
            factor *= boost
    if demo and pie == DEMO_DEAL[1] and (end_date - day).days < len(DEMO_DEAL[4]):
        factor *= DEMO_LIFT
    # Seeded per day and pie, so a day's noise never depends on the other days.
    noise = random.Random(f"{SEED}:{day}:{pie}").gauss(1, 0.07)
    return max(0, round(usual * factor * noise))


def clear(session):
    """Delete everything this session's shop has."""
    models = {m.local_table: m.class_ for m in Base.registry.mappers}
    for table in reversed(Base.metadata.sorted_tables):
        if issubclass(models[table], ShopOwned):
            session.execute(delete(models[table]))
    session.expire_all()


def _fill(session, end_date, demo=False):
    days = sales_dates(end_date)

    def save(*rows):
        session.add_all(rows)
        session.flush()  # assigns ids for the rows that follow

    save(RestaurantSettings(
        sales_tax_rate=PLACEHOLDER_TAX_RATE, time_zone="America/New_York", wage_region="upstate",
        demo_now=DEMO_NOW if demo else None,
        closed_holidays_through=DEMO_NOW.date() + HOLIDAYS_FOR if demo else None,  # the demo closes only Christmas
    ))
    maria = User(email="maria@pizzo.example", name=MANAGER, role="manager")
    save(maria)
    save(StaffProfile(user_id=maria.id, job="pizza_maker", hourly_wage_cents=None, hired_on=days[0]))
    for name, job, wage in STAFF:
        user = User(email=f"{name.split()[0].lower()}@pizzo.example", name=name, role="staff")
        save(user)
        save(StaffProfile(user_id=user.id, job=job, hourly_wage_cents=wage, hired_on=days[0],
                          minor=name in MINORS, also_jobs=ALSO_JOBS.get(name, [])))

    stock = {}
    for name, unit, label, size, price in INGREDIENTS:
        stock[name] = Ingredient(
            name=name, unit=unit, pack_label=label, pack_size=Decimal(size), pack_price_cents=price
        )
        save(stock[name])
        save(PriceHistory(
            ingredient_id=stock[name].id, pack_size=Decimal(size), pack_price_cents=price,
            effective_on=days[0],
        ))

    menu = {}
    for name, size, dough, sauce, cheese, pepperoni, price, usual in PIES:
        recipe = Recipe(name=name, size=size, dough_ball_oz=Decimal(dough))
        save(recipe)
        portions = [
            (FLOUR, dough * FLOUR_SHARE, "oz"),
            ("Pizza sauce", Decimal(sauce), "oz"),
            (CHEESE, Decimal(cheese), "oz"),
            ("Pepperoni", Decimal(pepperoni), "oz"),
            (YEAST, Decimal(1), "each"),
            (f"{size.capitalize()} box", Decimal(1), "each"),
        ]
        save(*(
            RecipeLine(recipe_id=recipe.id, ingredient_id=stock[item].id, portion=portion, unit=unit)
            for item, portion, unit in portions if portion
        ))
        menu[name] = MenuItem(recipe_id=recipe.id, name=name, price_cents=price)
        save(menu[name])
        save(*(
            DailySale(menu_item_id=menu[name].id, sold_on=day,
                      quantity=pies_sold(day, name, size, usual, end_date, demo))
            for day in days
        ))

    save(*(Event(name=name, kind=kind, event_date=day) for day, name, kind, _, _ in EVENTS
           if kind != "holiday"))
    past = [
        Deal(
            title=title, items=[{"menu_item_id": menu[pie].id, "quantity": quantity}],
            price_cents=price, weekdays=[weekday], status="ended",
            starts_on=end_date - timedelta(days=first), ends_on=end_date - timedelta(days=last),
        )
        for title, pie, quantity, price, weekday, first, last, _ in DEALS
    ]
    save(*past)
    for deal in past:
        [line] = deal.items
        for sale in session.scalars(select(DailySale).where(
                DailySale.menu_item_id == line["menu_item_id"],
                DailySale.sold_on.between(deal.starts_on, deal.ends_on))).all():
            if sale.sold_on.weekday() in deal.weekdays:
                save(DealSale(deal_id=deal.id, sold_on=sale.sold_on,
                              quantity=int(sale.quantity * DEAL_SHARE) // line["quantity"]))
    save(*(StaffingRule(job=job, minimum=least, pies_per_person=pies) for job, least, pies in STAFFING))
    if demo:
        title, pie, quantity, price, sold = DEMO_DEAL
        today = end_date + timedelta(days=1)
        deal = Deal(title=title, items=[{"menu_item_id": menu[pie].id, "quantity": quantity}], price_cents=price,
                    weekdays=list(range(7)), status="live", starts_on=today - timedelta(days=len(sold)),
                    ends_on=today + timedelta(days=2))
        save(deal, ClosedDay(day=date(2026, 12, 25), reason="Christmas Day"))
        save(*(DealSale(deal_id=deal.id, sold_on=deal.starts_on + timedelta(days=n), quantity=count)
               for n, count in enumerate(sold)))

    _fill_kitchen(session, end_date, stock, save)
    _fill_schedule(session, end_date + timedelta(days=1), save, demo)


def _fill_kitchen(session, end_date, stock, save):
    """Stock, dough, orders, bills, complaints and goals, as the shop closed on `end_date`."""
    def ago(days):
        return end_date - timedelta(days=days)

    maria = session.scalar(select(User.id).where(User.role == "manager"))
    dairy = Supplier(name="Lakeside Foods", email="orders@lakeside.example", phone="555-0101")
    dry = Supplier(name="Queen City Supply", email="orders@queencity.example", phone="555-0102")
    save(dairy, dry)

    def order(supplier, status, lines, received_on=None):
        row = Order(supplier_id=supplier.id, status=status, received_on=received_on)
        save(row)
        save(*(OrderLine(
            order_id=row.id, ingredient_id=stock[name].id, packs=packs, pack_size=stock[name].pack_size,
            packs_received=packs if status == "received" else None, pack_price_cents=stock[name].pack_price_cents,
        ) for name, packs in lines))
        return row

    def bill(supplier, for_order, number, lines, billed_on, due_on, paid_on=None):
        row = Bill(supplier_id=supplier.id, order_id=for_order.id, number=number, billed_on=billed_on,
                   due_on=due_on, paid_on=paid_on,
                   total_cents=sum(stock[name].pack_price_cents * packs for name, packs in lines))
        save(row)
        save(*(BillLine(bill_id=row.id, ingredient_id=stock[name].id, packs=packs, pack_size=stock[name].pack_size,
                        pack_price_cents=stock[name].pack_price_cents) for name, packs in lines))

    # Enough mozzarella arrives to end the week with 120 to 140 lb and exactly CHEESE_OVER_LB unaccounted for.
    opening = Decimal(100)
    used = recipe_use(session, find_ingredient(session, CHEESE), ago(7), end_date) + CHEESE_OVER_LB
    pack = stock[CHEESE].pack_size
    packs = packs_to_order(used + 120, opening, pack)
    save(InventoryCount(ingredient_id=stock[CHEESE].id, counted_on=ago(7), quantity=opening))
    save(InventoryCount(ingredient_id=stock[CHEESE].id, counted_on=end_date,
                        quantity=opening + packs * pack - used))
    save(*(InventoryCount(ingredient_id=stock[name].id, counted_on=end_date, quantity=Decimal(quantity))
           for name, quantity in COUNTS))

    first = [(CHEESE, packs // 2), ("Pepperoni", 2)]
    second = [(CHEESE, packs - packs // 2)]
    flour = [(FLOUR, 9), ("Pizza sauce", 30), ("Large box", 8), ("Medium box", 4)]
    bill(dairy, order(dairy, "received", first, ago(5)), "LF-2041", first, ago(5), ago(-9), ago(2))
    bill(dairy, order(dairy, "received", second, ago(2)), "LF-2055", second, ago(2), ago(-12))
    bill(dry, order(dry, "received", flour, ago(6)), "QC-778", flour, ago(6), ago(-4))
    order(dairy, "draft", [("Pepperoni", 1)])

    # Dough is made 2 days ahead. Older batches are used up, apart from 12 balls on their last day.
    for days in range(6, -1, -1):
        for size in ("large", "medium"):
            usual = sum(pie[-1] for pie in PIES if pie[1] == size)
            balls = round(usual * WEEKDAY_FACTOR[(ago(days) + timedelta(days=2)).weekday()])
            batch = DoughBatch(made_on=ago(days), size=size, balls=balls,
                               balls_left=balls if days < 2 else 12 if (days, size) == (2, "large") else 0)
            if (days, size) == (4, "medium"):
                batch.balls_tossed, batch.tossed_on = 9, end_date
            save(batch)

    save(*(Complaint(user_id=maria, kind=kind, channel=channel, note=note,
                     happened_at=to_utc(session, datetime.combine(ago(days), at)))
           for days, at, kind, channel, note in COMPLAINTS))
    save(*(Goal(metric=metric, period=period, target=Decimal(target)) for metric, period, target in GOALS))


def _fill_schedule(session, today, save, demo):
    """Published shifts up to this week, next week's draft, and requests waiting."""
    staff = {user.name: profile for profile, user in session.execute(
        select(StaffProfile, User).join(User, User.id == StaffProfile.user_id))}
    save(*(Availability(staff_profile_id=staff[name].id, weekday=weekday,
                        starts=time(hours[0]) if hours else None, ends=time(hours[1]) if hours else None)
           for name in dict.fromkeys(name for name, *_ in AVAILABILITY) for weekday in range(7)
           for hours in [next(((first, last) for who, weekdays, first, last in AVAILABILITY
                               if who == name and weekday in weekdays), None)]))

    this_week, shifts = monday_of(today), {}
    for number in range(-PAST_WEEKS, 2):
        monday = this_week + timedelta(weeks=number)
        week = [monday + timedelta(days=n) for n in range(7)]
        schedule = Schedule(
            week_start=monday, status="draft" if number == 1 else "published",
            published_at=None if number == 1 else to_utc(session, datetime.combine(monday - timedelta(days=4), time(12))),
            school_out=any((day.month, day.day) in ((12, 25), (1, 1)) for day in week))
        save(schedule)
        for name, weekdays, first, last, rest in SHIFTS + (NEXT_WEEK if number == 1 else []):
            for weekday in weekdays:
                shifts[name, week[weekday], first] = shift = Shift(
                    schedule_id=schedule.id, staff_profile_id=staff[name].id if name else None,
                    job=staff[name].job if name else "driver", break_minutes=rest,
                    starts_at=to_utc(session, datetime.combine(week[weekday], time(first))),
                    ends_at=to_utc(session, datetime.combine(week[weekday], time(last))))
                save(shift)

    # Dee calls in sick for their next published shift, if this week has one left. In the demo they do it live.
    dee, now = staff["Dee Carter"], to_utc(session, datetime.combine(today, time(8)))
    coming = [shift for (name, day, _), shift in shifts.items()
              if name == "Dee Carter" and today < day < this_week + timedelta(days=7)]
    if coming and not demo:
        call_in_sick(session, dee, coming[0], "Fever.", now)
    away = this_week + timedelta(days=16)
    ask_time_off(session, staff["Jo Kowalski"], away, away + timedelta(days=2), "Family visit.", today)
    ask_pay_advance(session, staff["Marcus Lee"], 10_000, "Car repair.")


def seed(engine, end_date=None, reset=False, demo=False):
    """Create Pizzo and return its id. All or nothing: an error changes nothing.

    `demo` fixes the shop's clock at DEMO_NOW and runs that morning's retrain and Morning Check.
    """
    if demo:
        end_date = DEMO_NOW.date() - timedelta(days=1)
    end_date = end_date or date.today() - timedelta(days=1)
    with engine.begin() as connection:
        with admin_session(connection) as admin:
            install(admin)
            shop = admin.scalar(select(Restaurant).where(Restaurant.slug == SLUG))
            if shop and not reset:
                raise SystemExit("Pizzo already exists. Use --reset to replace all of its data.")
            if not shop:
                shop = Restaurant(slug=SLUG, name="Pizzo")
                admin.add(shop)
                admin.flush()
            shop_id = shop.id
            with shop_session(connection, shop_id) as session:
                clear(session)
                _fill(session, end_date, demo)
                if demo:
                    retrain(session, DEMO_NOW.date())
                    run_morning_check(session, DEMO_NOW.date())
                session.commit()
            admin.commit()
    return shop_id


def main():
    parser = argparse.ArgumentParser(description="Create the Pizzo demo shop.")
    when = parser.add_mutually_exclusive_group()
    when.add_argument("--end-date", type=date.fromisoformat, help="last day of sales (default: yesterday)")
    when.add_argument("--demo", action="store_true", help="fix the shop's clock at 9:05 AM on Nov 20, 2026")
    parser.add_argument("--reset", action="store_true", help="replace all of Pizzo's existing data")
    args = parser.parse_args()
    engine = make_engine()
    seed(engine, args.end_date, args.reset, args.demo)
    print(f"Pizzo is ready in {engine.url.render_as_string(hide_password=True)}")


if __name__ == "__main__":
    main()
