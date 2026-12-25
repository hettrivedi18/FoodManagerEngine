# Food Manager Engine

[![tests](https://github.com/hettrivedi18/FoodManagerEngine/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/hettrivedi18/FoodManagerEngine/actions/workflows/tests.yml)

A web app that helps an independent pizza shop decide what to make, order and staff each day. Every night a shop has to guess how much dough to make for a day that hasn't happened yet. This app makes that guess from past sales, game days, holidays and deals, and shows its reasons.

It's built around Pizzo, a made-up pizza shop in Buffalo, NY.

**[Live demo](https://pizzo-demo.onrender.com)**: choose **Try the demo**, no account needed. The first visit can take about a minute, because the free server sleeps when nobody is using it.

![The Today page: a morning brief with what's short, what to order and who to schedule, next to yesterday's goals](docs/images/today.png)

## What it does

- **Morning Brief:** what's running short, dough about to expire, busy days ahead, and requests waiting for an answer.
- **Forecast:** pies, sales and a likely range for any day up to 14 days ahead, with what to make, order and staff. Past sales can be uploaded as a CSV file.
- **Dough, inventory and orders:** a nightly dough plan, stock from counts and recipes, and orders the manager approves. The app never orders by itself.
- **Recipes and costs:** the exact cost of every pie, updated from supplier bills.
- **Staff:** schedules with warnings about New York labor rules, sick calls, shift swaps and open shifts. Staff have their own pages, made for phones.
- **Deals:** a profit check before a deal goes live, and a feed for the shop's own website.

| The week ahead | A staff member's phone |
|---|---|
| ![The Forecast page: expected pies and sales for the next 7 days, with home games and holidays marked](docs/images/forecast-week.png) | <img src="docs/images/staff-phone.png" alt="My shifts on a phone: this week's shifts and open shifts" width="260"> |

## How good is the forecast?

The app compares a plain weekday average, a linear model and gradient boosting on the shop's own past sales, and uses the one that would have missed by the least. It checks again every night.

Average miss in pies a day. Lower is better, and **per size** matters most, because dough is made by size.

| | Pizzo: per pie | per size | whole shop | Test shop: per pie | per size | whole shop |
|---|---|---|---|---|---|---|
| **The app's pick at the time** | 2.17 | **3.55** | 5.76 | 0.97 | **4.52** | 15.09 |
| Weekday average | 2.35 | 4.00 | 6.59 | 0.97 | 4.48 | 15.08 |
| Linear | 6.34 | 12.39 | 24.41 | 0.97 | 4.92 | 18.75 |
| Gradient boosting | 2.06 | 3.21 | 5.05 | 0.97 | 4.48 | 15.11 |

- **Both datasets are synthetic.** Pizzo's sales come from this project's own generator, which uses weekdays, events and deals, the same things boosting looks at. A real shop would see bigger misses. The test shop uses outside data: the `pizzaplace` dataset from [great_tables](https://github.com/posit-dev/great-tables), whose makers also call it synthetic, moved forward 11 years.
- **On the outside data it's a tie.** Boosting is no better than the weekday average (4.48 each), and the app's pick is slightly worse (4.52). There the simple average is all you need.
- **"The app's pick at the time"** is the fair number: what the app would really have used, chosen before each period. The other rows are hindsight, one method for every period.
- Every row covers the same pies and days, in periods of 28 days, each forecast only from the sales before it. Pizzo: 3 periods, Aug 28 to Nov 19, about 118 pies a day. Test shop: 4 periods, Sep 2 to Dec 22, about 141 pies a day.

![The same table in the app, with hindsight scores and the app's real picks apart](docs/images/forecast-accuracy.png)

## Try it on your computer

You need Python 3.14.

```bash
git clone https://github.com/hettrivedi18/FoodManagerEngine.git
cd FoodManagerEngine
python3 -m venv venv && source venv/bin/activate     # Windows: venv\Scripts\activate
pip install -r requirements.txt

python -m scripts.build_demo                         # makes the demo shop in public-demo/
```

Then start the public demo. On macOS and Linux:

```bash
export SECRET_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")
BASE_URL=http://127.0.0.1:5002 PUBLIC_DEMO=true COOKIE_SECURE=false flask --app fme.web run -p 5002
```

Open http://127.0.0.1:5002 and choose **Try the demo**. Every visitor gets their own copy of the shop, which is deleted after an hour without use.

To run it as a normal shop, with logins, staff accounts and data that stays:

```bash
cp .env.example .env                                 # fill in SECRET_KEY, and set COOKIE_SECURE=false for local http
alembic upgrade head
python -m fme.seed --demo                            # the demo shop, with its clock fixed at Nov 20, 2026
python -m fme.set_password maria@pizzo.example
flask --app fme.web run -p 5001                      # http://127.0.0.1:5001
```

## Tests

```bash
pytest
```

More than 500 tests cover the money and dough math, forecasts, labor rules, logins and permissions, keeping shops apart, and the public demo. GitHub Actions runs them on every push and pull request. It also builds the public demo, sends 40 visitors through it and checks its memory use.

## The public demo

`render.yaml` sets it up on [Render](https://render.com)'s free plan. It's meant to be safe to leave open to anyone:

- Visitors sign in with a button. No account in the demo has a password.
- Password changes, resets, invites, staff access, document uploads and all email are turned off on the server, not just hidden.
- The server refuses to start in demo mode with any database but a demo shop's.
- Everything resets when the server restarts. The free plan also sleeps after 15 minutes, so the first visit can take a minute or more.

## Tech stack

- **Python 3.14** and **Flask**, with server-rendered pages and very little JavaScript
- **SQLAlchemy**, **Alembic** and **SQLite**
- **scikit-learn** for the forecast models
- **Argon2** password hashing, CSRF protection and rate limits (Flask-Login, Flask-WTF, Flask-Limiter)
- **pytest** and **GitHub Actions**; **gunicorn** on **Render**
- **FastMCP** for the MCP server below

## The MCP server

Version 1 was a [Model Context Protocol](https://modelcontextprotocol.io) server, so an AI assistant can ask about stock, waste risk and orders. It still works, and can read a shop's Morning Brief. It isn't part of the public demo. See [docs/v1.md](docs/v1.md) for how it works and why.

## More

- [V2_PLAN.md](V2_PLAN.md): what's built and what's next
- [CLAUDE.md](CLAUDE.md): how the code is organized
