# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Food Manager Engine is an MCP server for restaurant inventory: stock, waste risk, demand forecasts and order recommendations. It has a web dashboard branded **MISE**, the name of the longer-term product. `README.md` introduces v2, `docs/v1.md` holds v1's design reasoning, and `V2_PLAN.md` and `FUTURE_WORK.md` the planned work.

## Commands

Run everything from the repo root, because the default database path is relative.

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt

python database.py    # create and seed food_manager.db (deletes all existing rows first)
python server.py      # MCP server at http://127.0.0.1:8001/mcp
python web_app.py     # dashboard at http://127.0.0.1:5000 (second terminal; needs server.py running)

# v2 (separate database, pizzo.db)
alembic upgrade head                                 # create or update the tables
python -m fme.seed                                   # create the Pizzo demo shop; --reset replaces its data
python -m fme.seed --demo                            # same, with its clock fixed at 9:05 AM on Fri, Nov 20, 2026
cp .env.example .env                                 # then fill in SECRET_KEY; for local http set COOKIE_SECURE=false
python -m fme.set_password maria@pizzo.example       # set a manager's password; needed after every --reset
flask --app fme.web run -p 5001                      # v2 web app at http://127.0.0.1:5001
python -m fme.scheduler                              # nightly retrain and 9 AM Morning Check; run one copy
MCP_SHOP_SLUG=pizzo python server.py                 # lets get_morning_brief read that shop from pizzo.db
alembic revision --autogenerate --rev-id 0012 -m "what changed"   # after editing fme/models.py; review the result

python scripts/make_pizzaplace_csv.py                # outside sales for the test shop; needs demo/requirements.txt
python -m scripts.make_test_kitchen                  # create Pizzo Test Kitchen; --reset replaces only its data
python -m scripts.accuracy_table pizzo pizzo-test-kitchen   # forecast accuracy by method, for the README

python -m scripts.build_demo                         # build the public demo in public-demo/; never touches pizzo.db
python -m scripts.check_demo                         # start it like Render does and measure its memory (45 seconds)
PUBLIC_DEMO=true COOKIE_SECURE=false flask --app fme.web run -p 5002   # run it locally

python demo/record.py                                # rebuild the demo video; setup is at the top of the file

pytest                                               # all tests
pytest tests/test_costing.py::test_cost_table        # one test
```

- On macOS, open the dashboard at `127.0.0.1:5000`, not `localhost:5000`: AirPlay Receiver also listens on port 5000 and answers `localhost` with a 403. To use another port: `flask --app web_app run -p 5055`.
- `PIZZO_DB_URL` (e.g. `sqlite:////tmp/x.db`) points v2 at a different database. For v1, set `FOOD_DB_PATH`. It is read when `database.py` is imported, so set it before starting Python.
- v1 seed dates are relative to the day of seeding. Reseed if everything shows as expired.

### Tests

`pytest` collects only `tests/`, and every test uses a temporary database. No linter is configured. **Don't run `test_client.py`: it hangs.** It starts `server.py` over stdio, while `server.py` now serves HTTP, and a stuck run can leave a server holding port 8001.

To exercise the MCP tools without starting a server, connect a client in-process:

```python
from fastmcp import Client
import server
async with Client(server.mcp) as c:
    await c.call_tool("recommend_order", {"target_date": "2026-12-26"})
```

## v2: `fme/`

v2 rebuilds the product for one pizza shop, Pizzo, in phases listed in `V2_PLAN.md`. Phases A (models, scoping, costing, seed data), B (login, roles, invites, password resets, audit log), C (web app shell), D (pizza core), E (staff and scheduling), F (forecast, deals, Morning Check) and G (Forecast tab) are in place. The only v1 code that uses `fme/` is the `get_morning_brief` tool in `server.py`.

- **Restaurant scoping (`fme/db.py`):** app code must use `shop_session(engine, restaurant_id)`. It filters every ORM read, update and delete, fills in `restaurant_id` on new rows, and raises `ScopeError` for raw SQL, Core and bulk statements it can't filter. Don't work around it with `session.connection()`. `admin_session` is unfiltered and only for work that spans restaurants.
- **New tables** inherit `ShopOwned` and list their foreign keys in `links`, which adds `restaurant_id` to each key so rows can't point at another shop. `settings` is the only shared table and holds global rules such as NY labor law; per-shop values (tax rate, time zone, wage region) go in `restaurant_settings`. Only `admin_session` or a migration can write to `settings`. A tax rate with no `sales_tax_confirmed_at` is a placeholder.
- **Relationships are view-only.** Set the `*_id` columns yourself, and flush a parent before adding its children. `Deal.items` is JSON, so the database doesn't check its menu item ids.
- **Money (`fme/costing.py`):** integer cents in the database, `Decimal` in calculations, never floats. Round only the final total, half-up. Work from pack price ÷ pack size, not a rounded unit cost: a rounded sauce price makes a medium pepperoni $2.57 instead of $2.56.
- **Sizes** are `SIZES` in `models.py`, in display order, and a database check. Show only the sizes a shop has recipes for (`ball_weights()`), and write them with `show_size()` or the `size` filter.
- **Flour is 60% of a dough ball's weight** (`FLOUR_SHARE`). The cost table in `V2_PLAN.md` depends on it.

### Pizza core (Phase D)

- **Logic lives in `fme/`** (`forecast`, `dough`, `inventory`, `orders`, `bills`, `complaints`, `goals`), takes a session and `today`, and never commits. Views in `fme/web/` (`kitchen.py`, `buying.py`, `feedback.py`) read the form, call it and commit.
- **Dates:** get today from `shop_today()` in `fme/shop.py`, which uses the shop's time zone, not `date.today()`. Compare stored times with `now_utc(session)` from the same file, never `utcnow()`: the demo shop's clock is fixed (`restaurant_settings.demo_now`). `tests/test_dates.py` fails on any new use of the real clock. Complaint and shift times are stored in UTC.
- **Mistakes a user can fix** raise `Problem`; `@forms.or_show(page)` rolls back and shows the page again with a 400.
- **Counts are taken after closing**, so a count includes that day's sales and deliveries. On hand = last count + received - expected use since: flour from dough made, everything else from pies sold.
- **Orders** only move one step at a time through `advance()`. Deliveries come from received orders (`packs_received`), never from bills.
- **Bills** set ingredient prices, unless a newer price exists.
- `FLOUR`, `YEAST` and `CHEESE` in `costing.py` are ingredient names the logic looks up, so renaming those rows breaks it.
- **Never use `//` to round a `Decimal`:** it truncates toward zero. Use `round_up()`.
- Tests use the `quiet` fixture (recipes and prices, no activity) for known answers, and `nine_am` to fix the time.

### Staff and scheduling (Phase E)

- **Logic:** `staff` (profiles, availability, deactivating, documents), `schedule` (weeks, shifts, publishing, covers), `ny_rules` (warnings), `pay` (hours, estimated pay, sick leave), `requests` and `notifications`. Views are in `fme/web/team.py` (manager) and `portal.py` (staff).
- **NY rules** are JSON rows in `settings` with start dates. To change one, add a row with a later date in a migration, and to `RULES` for new databases. `RULES` holds one row per key, so it needs a small change first. The rules warn and never block.
- **Rules use the shop's clock**, so they work on `Block`s, made from a shift by `block()`. Lengths come from UTC, which keeps clock changes right.
- **Hours come from published shifts that have ended**; there is no time clock. `sent_home_at` records leaving early. Breaks are unpaid.
- **No hourly wage means salaried**, which only managers can be: no pay estimate, and only meal break and minor warnings.
- **Pay estimates use today's wage**, also for past weeks. No wage history is kept outside the audit log.
- **A shift with no person** is open, or "needs cover" when `called_out_id` is set.
- **Change shifts only through `schedule.py`**: it notifies people, closes swaps and pick-up requests, and settles sick calls. Staff see published weeks only.
- **Open shifts:** staff ask with `ask_pickup()` and the manager approves. `check_cover()` decides who may take a shift, both when they ask and on approval; it blocks over 40 hours and minors' limits. A manager assigning someone by hand only gets warnings. `StaffProfile.jobs` is the main job plus "Also works". Never show staff who called out.
- **Sick calls** take effect at once and can't be denied. Swaps need the coworker's yes, then the manager's.
- **Portal views** use `@staff_view`, which passes the person's own profile. Check that a row belongs to that profile, because `forms.find` only checks the shop.
- **Documents** are stored in the database, unencrypted, and always sent as downloads. Only the document and sales uploads may exceed the app's 64 KB form limit (`allow_uploads()` in `team.py`).
- **Template name `waiting`** is the badge counts on every page, so don't pass a value with that name.
- Tests build shifts with `add_shift()` from `conftest.py`.

### Forecast, deals and Morning Check (Phase F)

- **Forecast (`forecast.py`):** per menu item. Under 6 weeks it averages ordinary same weekdays. After that the shop uses one `Choice` for all its pies: `weekday`, `linear` (v1's weekend model) or `boosting`, each per pie or top-down. The chosen model is refitted when needed and cached, so new sales, events and deals count at once.
- **Choosing:** `backtest()` tests every choice on up to four 28-day periods, each forecast only from the 6+ weeks before it. The lowest miss per *size* wins, because dough is made by size; a tie goes to the simpler one. `retrain()` saves all of them nightly in `forecast_backtests`. `forecast_runs` is the old per-pie record and isn't used.
- **Two kinds of score:** the method rows are hindsight, and "The app's pick at the time" (`pick_scores()`) is what the shop would really have used. Quote the pick, never the best row. `score()` covers the same pies and days for all of them.
- **Top-down** gives pies selling under 5 a day (`LOW_VOLUME`) their share of the shop's total. The total leaves deals out, and pies in a deal keep their own forecast.
- **Use `history.expect()`**, not `ItemHistory.expect()`, which skips top-down. `history.before(day)` is the same history as it stood that morning.
- **Events (`events.py`):** NY holidays come from the `holidays` library and aren't stored. An event changes the forecast only if the pie's history has one of the same `group`; otherwise it's listed in `not_counted`. All home games are one group.
- **Closed days** give no forecast, no dough and no zero-sales day. `days_covered()` in `dough.py` moves dough-making to another night around them, so one night can cover two days.
- **Deals (`deals.py`):** `go_live()` needs the `stamp` of the profit check the manager saw, so it fails if a price changed. Use `state()`, not `status`: a live deal ends by itself after its last day. A pie's first deal uses the average lift of past deals.
- **Deal orders** are in `deal_sales`, and their pies are also in `daily_sales`. Pass `discounts()` to `sales_dollars()` and `food_cost_percent()`, or deals count at full price.
- **Morning Check (`morning.py`):** `checks()` only reads. Each line needs a stable `key`, because Today compares the saved brief with a fresh check to mark lines done or new. Never put a sick call's reason in a line.
- **Scheduler:** looks at every shop's own clock each minute and runs what's due and not saved yet.
- **Public feed (`web/public.py`):** `/r/<slug>/deals.json` is open to anyone, so add nothing private. `deals-embed.js` runs on other people's sites: text only, never HTML.
- **`get_morning_brief`** takes its shop from `MCP_SHOP_SLUG`, never from the caller, because the MCP server has no login.
- **The seed** leaves Christmas open; only `--demo` closes it. `--demo` also leaves out Dee's sick call, which happens live in the demo video.

### Forecast tab (Phase G)

- **`outlook.py`** builds the Day and Week views on top of `forecast_days()`. It adds dollars, a range, ingredients, staff and accuracy, and never predicts pies itself.
- **The week starts today**, so last week's same 7 days are complete. Last year is 364 days back, to keep weekdays aligned. Only days with sales on both sides are compared.
- **Week flour** is for dough made on those 7 nights (days up to 9 ahead), not for the 7 days shown.
- **Range:** 80% of the last 28 days, from `History.tested()`, which learned only from earlier sales. While learning, it's the weekday's lowest and highest.
- **Accuracy** forecasts each of the last 7 days again from only the sales before it, with the choice as it stood 7 days ago. Forecasts aren't stored.
- **Expected deal dollars** use `deal_share()`, the share of possible deal orders taken in the past. With none, they use menu prices and `full_price` names the deals.
- **CSV upload (`sales_import.py`):** all or nothing. `preview()` holds every rule and `save()` runs it again. A changed item match shows a new preview before saving. The file's text is deleted from `sales_uploads` on save; the matching is kept for the next file.
- **A pie missing from a day with other sales** is saved as 0, but never over a saved number. A day with no sales is left out, not saved as 0.
- **Closed holidays:** `closed_holidays_through` is how far the shop's answer reaches. The question returns 30 days before that. Reopened days stay open.

### Test shop (`scripts/`)

- **Pizzo Test Kitchen** is a second shop in the same database, on the real date, for trying uploads with data we didn't make. Its recipes and costs are placeholders.
- **The CSV** is great_tables' `pizzaplace` moved forward 11 years. Its makers call it synthetic, so never present it as a real shop's sales.
- **Its 91 pies are the speed test.** The first forecast page after a start takes about 10 seconds and later ones about 1; the caches in `forecast.py` are sized for it.

### Public demo (`fme/web/demo.py`)

- **`PUBLIC_DEMO=true`** turns it on; only `render.yaml` and local tries should set it. It ignores `PIZZO_DB_URL` and uses the files in `public-demo/`, and won't start with a shop that isn't a demo, any password, debug mode or a hidden banner.
- **Each visitor gets a copy** of `clean.db`, found by a token in their signed cookie. One engine opens the right file from `g.visitor_database`. Copies are tracked in memory, so run one process.
- **New forms are blocked** in the demo until they're added to `ALLOWED`, and a test fails until they're in one of the two lists. Don't allow anything that sends email, stores files or changes who can log in.
- **`predictions.pickle`** holds the main pages' forecasts, made by the build. Keep scikit-learn imported only inside `fit()`: it takes 130 MB, and Render's free plan has 512.
- **`TRUSTED_PROXIES`** is how many proxies add to `X-Forwarded-For`. Too high lets visitors fake their address.
- **`requirements-web.txt`** is all that Render installs. `requirements.txt` adds the MCP server, scheduler and tests.

### Demo video (`demo/`)

- **`script.md`** holds the narration, which is also the captions. Its numbered lines go with the steps in `SCENES` in `record.py`, in order.
- **`record.py`** films the scenes at the same time, each on its own copy of the demo shop. `look()` stops the recording if the page doesn't show the numbers the narration says, so a seed or forecast change can mean editing the script.
- **`HIDE_DEMO_BANNER=true`** hides the demo banner. Only `record.py` may set it, because it puts "Demo data" in the caption strip instead.
- **`{pick}` and `{weekday}`** in the script are filled in from the accuracy table, so don't type those numbers.
- **Captions are pictures** because Homebrew's ffmpeg can't draw text.

### v2 web app: `fme/web/`

- **Every page needs a login** unless its view is marked `@public`. Give every manager page `@role_required("manager")`. `tests/test_roles.py` checks all routes and fails if staff can open a page that isn't on its lists.
- **Sections (`nav.py`):** one list drives the sidebar, the phone tabs and the More page. A section with a `phase` gets a placeholder page automatically; to build the real page, add its view to a module in `fme/web/` and remove `phase`. New staff sections also go in `STAFF_ONLY` in `tests/test_roles.py`.
- **Templates:** signed-in pages extend `app.html`; signed-out pages extend `base.html`. Shared styles are in `static/css/app.css`; `login.css` and `today.css` are for one page each. v1 uses `static/style.css` and `static/dashboard.js`.
- **`static/` is public**, so nothing private goes there. The login page is public too: its morning brief is fixed example text and must never show real shop data.
- **Today** is built by `today_data.py`, and its brief by `fme/morning.py`.
- **Database access in a view:** use `g.db`, a `shop_session` for the logged-in user's restaurant. Only `find_user` and `find_token` in `fme/security.py`, `find_shop` in `fme/shop.py` and the scheduler look across restaurants.
- **Forms** need the hidden `csrf_token` field.
- **Passwords:** change them only through `set_password()`, which also ends the user's sessions and cancels their unused links.
- **Audit:** call `record_audit()` before the commit that saves the change, for logins, order approvals, price changes (bills and menu), deals going live or ending, schedule publishes and wage changes. Never pass it passwords or link tokens.
- **Email** goes through `send_mail()`; commit first. `MAIL_BACKEND=outbox` stores working reset links in plain text, so never use it in production.
- **Rate limits** are kept in memory and use the client's IP address. Running several processes needs shared storage, and running behind a proxy needs `TRUSTED_PROXIES`.
- **MCP tools** may read data or create drafts, never approve anything.

## v1 architecture

```
browser (static/dashboard.js) -> Flask relay (web_app.py, :5000) -> MCP server (server.py, :8001) -> SQLite (database.py)
```

- **`server.py` holds all the business logic**, as FastMCP tools. The tools also call each other as plain functions: `recommend_order` builds on `predict_demand`, `get_inventory` and `check_waste_risk`.
- **`web_app.py` is a thin relay** with no logic or database access. Each `/api/*` route opens a new MCP client, calls one tool and returns its JSON. A new tool needs its own route before the dashboard can use it. The `date` query parameter maps to the tools' `target_date`; it isn't validated, so a missing or malformed date returns a 500.
- **`dashboard.js` is plain JavaScript with no build step.** Rings, forecast bars and the order table all render from `state.plan`, the `/api/recommend` response, so renaming a field in `recommend_order` breaks all three. The dashboard doesn't call `/api/predict`.
- **"Sous", the dashboard assistant, is not an LLM.** `handleCommand` matches keywords by regex and fills in templates from live data.

## v1 behavior to preserve

- Forecasting fits a separate linear regression per item on every call, with `is_weekend` as the only feature. All weekdays therefore get the same prediction, as do both weekend days. An item with no sales history makes `predict_demand` and `recommend_order` fail for every item.
- `is_waste_risk` is informational and deliberately does not reduce the order quantity: running out is considered worse than slight overstock.
- `reorder_threshold` is stored but not used by any logic.
- Dates are ISO `YYYY-MM-DD` strings throughout, and SQL compares them as text.
- The 3-day waste window is set in `check_waste_risk` and repeated as text in `dashboard.js` and `index.html`.

## docs/v1.md is out of date on

- Transport: it says stdio, but the server uses HTTP on port 8001.
- Frontend: it says there is none, but the dashboard exists.
- `test_client.py`: it recommends the script for testing, but the script no longer works (see Tests).
