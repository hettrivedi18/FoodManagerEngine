# Food Manager Engine v2: Pizza Edition

## Next session (paused Dec 23, 2026, on branch `v2-h-demo`)

**Done in Phase H**
- Open-shift pick-up with "Also works" jobs, and its tests.
- `demo/script.md`: the 12 narration lines. Line 7 says "123 large dough balls, and forty medium", to match the app.
- `demo/record.py`: records the video with synced AI narration, captions and optional music. A first 84-second video is built at `demo/pizzo-demo.mp4`. It isn't in git, and it still shows the old demo banner.
- Test shop with outside data, five pie sizes, and clearer forecast dates.
- Forecast model selection: one method per shop, picked by rolling 28-day backtests from the weekday average, linear and boosting, each per pie or top-down. All 454 tests pass.

**Left to do**
- **Video:** watch it and listen to the voice, then approve it or change `demo/script.md` and re-record. Decide whether to commit the file (9.6 MB) or host it elsewhere.
- **Narration to check:** line 3 ("built for chains"), since 7shifts and Toast also sell to small shops; line 5 ("AI kitchen manager"), since Sous is fixed rules and the page says "Ask Sous: coming soon".
- **README:** see Phase H, part 3. Replace its per-pie MAE table with the one below, for both shops, and say both datasets are synthetic.
- **`DECISIONS.md`:** see part 4. Line 12 of the narration ("Every decision written down") depends on it.
- **GitHub Actions:** see part 5.

**Forecast work to do (planned, not built)**
- **Precompute:** make the forecasts in the nightly refresh and cache them, so the Forecast page loads instantly. Today the first page after a start takes about 10 seconds with 91 pies.

**Accuracy, ready for the README** (`python -m scripts.accuracy_table pizzo pizzo-test-kitchen`). MAE in pies a day. Both datasets are synthetic: Pizzo's sales are made by our own seed from weekday, event and deal effects, and the test shop's are great_tables' `pizzaplace`. Each period is forecast only from the sales before it, and "the app's pick" is what it would have chosen on that period's first morning.

| | Pizzo: per pie | per size | whole shop | Test shop: per pie | per size | whole shop |
|---|---|---|---|---|---|---|
| **The app's pick** | 2.17 | 3.55 | 5.76 | 0.97 | 4.52 | 15.09 |
| Weekday average | 2.35 | 4.00 | 6.59 | 0.97 | 4.48 | 15.08 |
| Linear (v1's model) | 6.34 | 12.39 | 24.41 | 0.97 | 4.92 | 18.75 |
| Gradient boosting | 2.06 | 3.21 | 5.05 | 0.97 | 4.48 | 15.11 |

Pizzo: 3 periods, Aug 28 to Nov 19, about 118 pies a day. Test shop: 4 periods, Sep 2 to Dec 22, about 141 pies a day. On the test shop nothing beats the weekday average, and top-down (4.52 per size) doesn't help.

**To install**
- Nothing on the current Mac: ffmpeg, Playwright with its browser, Piper and the voice are installed.
- On another computer: `brew install ffmpeg`, `pip install -r requirements.txt -r demo/requirements.txt`, then `playwright install chromium`. The voice downloads on the first recording.
- Optional: a music file you have the rights to use, saved as `demo/music.mp3`.
- `pizzo.db` is up to date (migration 0010) and also holds Pizzo Test Kitchen. Set its password with `python -m fme.set_password manager@test-kitchen.example`.

---

**v2 is built for one kind of restaurant first: a pizza shop.** Pizza has a short, predictable ingredient list (dough, sauce, cheese, toppings, boxes), so every number in the app can be exact. Once it works perfectly for one pizza shop, we generalize.

**Demo restaurant:** *Pizzo*, a fictional Buffalo pizza-and-wings shop. All data is sample data.
**Logos:** `static/brand/pizzo-logo.svg` (round green badge, the brand mark) and `static/brand/food-manager-engine-logo.svg` (product).

**Three pillars:** Security · A bright, simple web app · Pizza-smart features.
**Rule:** precise and finished beats big and half-done. Anything not finished well moves to "Later."

**Stack** (same as v1, so we move fast): Flask + Jinja, SQLite via SQLAlchemy + Alembic, FastMCP, scikit-learn, pytest. No React in v2.

---

## The pizza model (the heart of v2)

### Ingredients and demo prices
These are **demo prices** for seeding. The real app updates them from supplier bills. Mozzarella is the price to watch: it's the biggest cost on a pie, and wholesale cheese follows the CME block-cheese market.

| Ingredient | Pack | Demo price | Unit cost |
|---|---|---|---|
| High-gluten flour | 50 lb bag | $24.00 | $0.48 / lb |
| Pizza sauce | #10 can (105 oz) | $7.00 | $0.067 / oz |
| Low-moisture mozzarella, shredded | 5 lb bag ×4 (20 lb) | $52.00 | $2.60 / lb |
| Pepperoni, sliced | 25 lb case | $95.00 | $3.80 / lb |
| Chicken wings | 40 lb case | $112.00 | $2.80 / lb |
| Yeast, oil, salt | per dough ball | | ~$0.05 |
| Large box (16") | 50 bundle | $27.50 | $0.55 each |
| Medium box (12") | 50 bundle | $20.00 | $0.40 each |

### Recipe cards (portion per pie)
| | Large 16" | Medium 12" |
|---|---|---|
| Dough ball | 22 oz | 13 oz |
| Sauce | 6 oz | 4 oz |
| Mozzarella | 12 oz | 7 oz |
| Pepperoni | 3 oz | 2 oz |

### Cost per pie (computed by the app, never typed in)
| Pie | Food + box cost | Menu price | Food cost % |
|---|---|---|---|
| Large cheese | $3.35 | $17.99 | 18.6% |
| Large pepperoni | $4.06 | $19.99 | 20.3% |
| Medium cheese | $2.09 | $13.99 | 14.9% |
| Medium pepperoni | $2.56 | $15.49 | 16.5% |

Formula: `cost = Σ (portion × unit cost) + box`. `food cost % = cost ÷ menu price`.
Round only the final total, half-up.
When a supplier bill changes a unit price, every recipe cost updates automatically.

---

## Pizza superpowers (what makes the demo special)

1. **Dough-ball planner.** Dough cold-ferments for 1–3 days, so the shop must decide *today* how much to make for the weekend. The engine forecasts pies by size **2 days ahead** and says: *"Make 84 large + 40 medium dough balls tonight for Saturday. That needs 89 lb of flour; you have 61 lb, so order one 50 lb bag."* Dough older than 3 days is flagged as waste risk.
2. **Live recipe costing.** Every pie's cost and food cost % is calculated from recipe cards plus the latest bill prices. Alert: *"Mozzarella up $0.30/lb: large cheese now costs $3.57 (19.8%)."*
3. **Cheese check (ideal vs. actual).** Pies sold × recipe = what you *should* have used. Inventory counts = what you *did* use. *"This week you used 18 lb more mozzarella than your recipes say. That's about $47. Check portioning."* This is a real metric pizzerias track, and an impressive demo.
4. **Game-day and event forecasting.** Bills home games, the Super Bowl, Friday nights, holidays and active deals are inputs to the forecast. Each forecast says *why*: *"+40% large pies: Bills home game Sunday."*
5. **Deal profit check.** Before publishing *"2 large pepperoni for $30,"* the app shows: cost $8.12, food cost 27.1%, versus 20.3% at full price. The manager decides with real numbers.

---

## Pillar 1: Security and accounts

- Every record has a `restaurant_id`, and every query is filtered by it. Restaurant A can never see restaurant B.
- **Roles:** **Manager** (everything for their shop) and **Staff** (only their own shifts, requests, hours, documents). Managers invite staff by link; staff set their own password.

| Must-have | How |
|---|---|
| Password hashing | `argon2-cffi` |
| Sessions | `Flask-Login`; cookies `HttpOnly`, `Secure`, `SameSite=Lax`; 8-hour timeout |
| CSRF | `Flask-WTF` on every POST |
| Brute force | `Flask-Limiter`: 5 login tries per minute |
| Role checks | `@role_required("manager")` on every manager route |
| Secrets | `SECRET_KEY` in `.env`, never in git |
| Audit log | Logins, order approvals, price changes, schedule publishes, wage changes |
| MCP safety | MCP tools read data or create **drafts** only. A logged-in manager approves |

**Manager sees:** Today · Dough plan · Inventory · Orders (draft → approved → sent → received) · Bills (paid/unpaid) · Recipes & costs · Sales & tax summary (each shop sets its own tax rate in `restaurant_settings`) · Staff · Schedule · Requests · Deals.

**Staff sees:** My shifts · Availability · Requests (sick call-out, time off, swap, pay advance; each pending, approved or denied) · My hours (overtime, sick-leave balance, *estimated* pay, clearly labeled) · Documents · Notifications.

No real payroll or tax filing in v2.

---

## Pillar 2: The web app

- **For:** busy pizza-shop managers and staff, often on a phone, hands covered in flour. Plain words, big buttons, one job per screen.
- **Login page:** Pizzo logo, "Powered by Food Manager Engine," and a clean sign-in card. Next to it, a bright preview of the day: *"Make 84 dough balls tonight · Bills game Sunday · 2 requests waiting."* One soft entrance animation, nothing else moving.
- **Colors (light, calm, trustworthy; matched to the green badge):**
  | Name | Hex | Use |
  |---|---|---|
  | Flour | `#FAFAF6` | Page background (a barely-warm white, not heavy cream) |
  | White | `#FFFFFF` | Cards and panels |
  | Basil | `#2F7D4F` | Brand color and main buttons (same green as the logo) |
  | Mint | `#E7F3EC` | Soft green panels, selected rows, success states |
  | Lake blue | `#2E6DB4` | Links, info, charts: the trust color |
  | Sky | `#E8F1FA` | Soft blue panels and info notes |
  | Saffron | `#F2B33D` | Highlights and deals only (small doses) |
  | Tomato | `#D9473A` | Warnings and waste only, never decoration |
  | Ink | `#1F2A24` | Text |
  | Stone | `#5F6B64` | Secondary text |
  Rules: mostly flour and white with green and blue doing the work. Saffron and tomato are accents that mean something. Text and buttons meet WCAG AA contrast.
- **Type:** *Bricolage Grotesque* for headings, *Atkinson Hyperlegible* for everything else (built for readability).
- **Layout:**
  - A left sidebar with icon + word per section; a bottom tab bar on phones.
  - **Today** is a widget board: tonight's dough plan, sales vs. forecast, food cost %, cheese check, who's working, requests waiting.
- **Quality floor:** works on a phone, visible keyboard focus, never color alone (icons + words), respects reduced motion.
- The dark MISE dashboard is retired.

---

## Pillar 3: Staff and deals

### Staff and scheduling
- **Roles:** dough maker, pizza maker, oven, cashier, delivery driver, dishwasher.
- The manager sets the **minimum staff per role per shift**. The forecast suggests extra staff: *"Bills game: +1 oven, +2 drivers."*
- **Schedule builder:** live warnings before publishing.
- **Weekly schedule (the manager's Schedule page):** a weekly grid.
  - Rows are every staff member, including the manager; columns are Mon–Sun. Each cell shows that person's shifts with role and times.
  - Filters by role: dough, pizza maker, oven, cashier, delivery, dishwasher.
  - Each person's weekly hours are shown, with overtime and NY rule warnings inline.
  - Open shifts and "needs cover" have their own row.
  - The manager's own shifts appear in this grid, so managers don't need a separate "My shifts" page.
  - Staff still see only their own shifts.
- **Hours** come from the published schedule (no time clock); the manager can record "sent home early." A manager with no hourly wage is salaried.
- **Swaps** give a shift to a coworker: they agree first, then the manager approves.
- **Requests:** a sick call-out marks the shift "needs cover" and suggests available staff who won't go into overtime.
- **Open shifts:** staff ask to pick one up, and the manager approves (built in Phase H).

### New York rules (stored as settings with effective dates; the app warns, the manager decides)
*"Guidance, not legal advice. Check NY DOL for current rules."*

| Rule | Check |
|---|---|
| Minimum wage | Upstate $16.00 and downstate $17.00 since Jan 1, 2026. No inflation increase on Jan 1, 2027 |
| Overtime | Over 40 hours/week = 1.5× regular rate |
| Spread of hours | Workday longer than 10 hours start to end = 1 extra hour at minimum wage |
| Call-in pay | Sent home early: at least 3 hours' pay for one shift |
| Meal breaks | Over 6 hours across 11am–2pm: 30 min. Over 6 hours starting 1pm–6am: 45 min. Before 11am to after 7pm: extra 20 min between 5 and 7pm |
| Sick leave | 1 hour per 30 worked. Cap 40 hours/year (5–99 employees) or 56 (100+) |
| Minors 16–17, school in session | 4 hours Mon–Thu, 8 hours Fri–Sun, 28/week, 6am–10pm on school nights, at most 6 days. No school all week: 8 hours/day, 48/week, until midnight |

### Deals
- A deal has a title, the pies included, a price, dates, days of the week, and a status: draft, live or ended.
- The **profit check** must be shown before a deal can go live.
- Live deals feed the forecast.
- **Website connection (optional):** a public, read-only `/r/<slug>/deals.json` and a one-line embed snippet the shop can paste into its own website. Live deals only, no private data.

### 9:00 AM Morning Check (automatic, every day)
Before the shop opens, the engine runs a daily check and puts a **Morning Brief** at the top of Today. It also notifies the manager.

**Goals (set by the manager, per day or week):** sales target, food cost % target, labor cost % target, waste target (lb or $). The brief shows yesterday's results against each goal: hit or missed, and by how much.

**What it checks:**
| Check | Example line in the brief |
|---|---|
| Complaints | "2 new complaints: cold pizza (delivery), wrong order. Both Friday 8–9pm." |
| Staff requests and call-outs | "Maria called in sick for tonight; 2 available covers." |
| Waste risk | "Dough from Sunday expires today: 12 balls." |
| Low stock vs. forecast | "Mozzarella: 22 lb on hand, 31 lb needed by Saturday." |
| Today's dough plan | "Make 84 large + 40 medium tonight for Saturday." |
| Schedule rule warnings | "Jake would hit 42 hours this week." |
| Unpaid bills due soon | "Sysco bill $612 due Friday." |
| Live and ending deals | "'2 large for $30' ends Sunday." |
| Missing data | "No sales entered for yesterday." "No inventory count since Tuesday." |
| Goals | "Yesterday: sales $2,140 (goal $2,000 ✓), food cost 27% (goal 26% ✗)." |

**Complaints:** staff or the manager log a complaint in seconds (type: late, cold, wrong order, quality, staff; channel: phone, in person, delivery app, review; optional order note). The brief groups repeats so patterns stand out: *"3 'cold pizza' complaints this week, all delivery after 8pm."*

**How it's built:**
- A scheduler (`APScheduler`) runs `morning_check(restaurant_id)` at 9:00 AM in the restaurant's own time zone (a setting).
- Every brief is saved, so the manager can look back.
- The check **only reads and reports**. It never changes orders or schedules by itself; suggested actions are one-tap buttons the manager confirms.
- An MCP tool, `get_morning_brief`, lets Sous answer "What do I need to know today?"
- Tests: a fixed seed date produces a known brief (each check has a test).

---

## Data model
`restaurants`, `users`, `staff_profiles`, `ingredients` (unit, unit cost), `price_history`, `recipes` + `recipe_lines` (pie size → ingredient portions), `menu_items` (price), `daily_sales` (pies sold by item), `inventory_counts`, `dough_batches` (made date, balls, size), `suppliers`, `orders` + `order_lines`, `bills`, `events` (holiday / game / custom), `deals`, `shifts`, `schedules`, `requests`, `notifications`, `complaints`, `goals`, `morning_briefs`, `audit_log`, `restaurant_settings`, `settings`.

Every table except `settings` has `restaurant_id`.

- `settings`: global rules shared by every shop, such as the NY labor rules, with effective dates.
- `restaurant_settings`: one row per shop, with `sales_tax_rate`, `sales_tax_confirmed_at` (empty until the manager confirms the rate), `time_zone` (e.g. `America/New_York`), `wage_region` (upstate/downstate) and `morning_check_time` (default 09:00).

**Seed data:** Pizzo with 1 manager, 6 staff, the recipes above, and **120 days** of pie sales with realistic patterns (Friday/Saturday peaks, Bills home games, Super Bowl, holidays, two past deals), so the forecast has something real to learn.

---

## Build order (each phase ends with `pytest` passing and a commit)

| Phase | What | Done when |
|---|---|---|
| **A. Foundation** | Models, Alembic, restaurant scoping, pizza seed data | Test proves restaurant A can't read B; recipe cost test matches the table above |
| **B. Security** | Login, invites, roles, CSRF, rate limit, audit log | Tests: wrong password, lockout after 5, staff blocked from manager pages |
| **C. Web app shell** | Login page with logos, sidebar, Today board, mobile layout | Reviewed on phone and laptop screenshots |
| **D. Pizza core** | Recipes & live costing, dough planner, cheese check, orders, bills, complaints log, goals | Dough plan and cheese variance have tests with known answers |
| **E. Staff** | Staff portal, schedule builder (weekly grid), requests, NY rule warnings | One test per NY rule |
| **F. Forecast + deals + Morning Check** | Events, gradient boosting vs. baseline (MAE, time split), "why" text, deals with profit check, public feed, 9 AM Morning Brief | MAE table in README; deals.json shows live deals only |
| **G. Forecast tab** | Sales history upload, day forecast, week forecast, accuracy (details below) | Known history gives a known day and week forecast; staff get 403 on Forecast |
| **H. Pick-up + demo** | Open-shift pick-up, narrated demo video, README, decision log, GitHub Actions (details below) | Pick-up tests pass; `python demo/record.py` rebuilds a video of up to 2 minutes; pytest passes on GitHub; a stranger runs the app in 5 minutes |

### Phase F: details (built)
- **Deal prices:** once deals exist, sales and food cost use the actual deal price for deal orders, not the full menu price. Test with *"2 large pepperoni for $30"*: sales $30.00, food cost 27.1%.
- **Missing data:** the Morning Check flags *"No sales entered for yesterday"* and *"No inventory count since X"*.
- **Closed days:** restaurants can mark closed days (e.g. Christmas). Closed days need no dough plan and aren't zero-sales days for the forecast.

### Phase G: Forecast tab
New sidebar section "Forecast" (manager only), with three views:

**1. Upload history**
- Upload past sales CSV (date, item, size, quantity), preview, item mapping, validation, closed days, re-import updates instead of duplicating.
- After upload: *"Trained on 112 days (Sep 1 – Dec 21). Ready."*

**2. Day forecast** (pick any date up to 14 days ahead)
- Total pies and expected sales ($) for that day, with a range (low–high).
- Breakdown by item and size (large cheese, large pepperoni, medium...).
- What it means for the kitchen: dough balls to make (and which night), mozzarella, flour, sauce, pepperoni needed, boxes.
- Plain-language reasons: *"+40% Bills home game"*, *"Friday peak"*, *"Deal: 2 large for $30"*.
- Suggested extra staff by role.

**3. Week forecast** (next 7 days)
- One bar per day with expected pies and sales ($), events marked.
- Week totals: pies, sales, food cost estimate, ingredients to order for the week.
- Compared with the same week last year (if history exists) and last week.
- "Busiest day" and "slowest day" called out in one sentence.

**Setup: holidays closed**
- During setup, ask the shop which holidays it's closed (Christmas, Thanksgiving, etc.) and save them as closed days.

**Always show**
- Accuracy: last 7 days forecast vs actual, as % accuracy.
- Cold start: under 6 weeks of data, use day-of-week averages and show *"Learning: X of 6 weeks of data"*.
- Model: weekday average, linear or gradient boosting, best by MAE on rolling 28-day backtests, chosen again nightly after sales are entered.

**Tests:** known history gives a known day and week forecast, ingredient math from forecast matches recipe cards, cold start path, accuracy calculation, CSV validation, holidays picked in setup become closed days, staff get 403 on Forecast.

### Phase H: Open-shift pick-up and demo
There is no separate tester phase. The AI tester agent is a future project (see "Later").

**1. Open-shift pick-up** (first; missed in Phase E)
- Staff see open shifts that match their jobs and availability, and ask to pick one up. The manager approves or denies.
- **"Also works" jobs** on staff profiles, set by the manager. Sam (dough) also works oven.
- Blocked, both when they ask and on approval: over 40 hours, minors' limits, approved time off, or another shift at that time. The manager can still assign anyone by hand, with warnings.
- Approving it assigns the shift, settles the sick call and closes other requests for that shift.
- Staff never see who called out or why.

**2. Automated demo video** (`demo/record.py`, Playwright, on data from `python -m fme.seed --demo`)
- **Opening:** the nightly dough bet, over the Pizzo badge, login and Today.
- **Maria's morning:** login (Sous animation), Morning Brief, dough plan with the Bills game, cheese check (*"+18 lb over recipe, about $47"*).
- **Deal launch:** *"2 large pepperoni for $30"*: profit check, go live, and it appears through the embed.
- **Dee's sick call**, on a phone-size screen: Sam picks up the open shift, Maria approves.
- **Forecast tab:** upload history, then the day and week forecast.
- Steady pace with short pauses, a caption for each step, and the Pizzo + Food Manager Engine badges at the start and end.
- ffmpeg stitches it into one MP4 of up to 2 minutes. One command re-records it.

**3. README**
- What it is, the problem for pizza shops, screenshots, the MAE table (labeled as synthetic data), how to run it in 5 minutes, and an architecture diagram.

**4. `DECISIONS.md`**
- A log of every key design choice, each with the reason and the rejected alternative: Decimal money and rounding, restaurant scoping, 404 vs 403, report-only automation, password reset without account enumeration, scheduled vs clocked hours, cold start, baseline vs boosting, deal pricing, closed days.

**5. GitHub Actions**
- Run pytest on every push, with a status badge in the README.

**6. AI narration, synced automatically**
- `demo/script.md` has one short narration line per step; the same lines become the captions.
- Piper TTS (offline, free) generates each line's audio. The first run downloads an English voice. If Piper isn't installed, macOS `say` is used.
- The recorder measures each clip and holds that step on screen for the clip's length plus a short pause, so voice and video stay in sync.
- ffmpeg merges video, narration and captions into `demo/pizzo-demo.mp4` (up to 2 minutes).
- Optional music: if `demo/music.mp3` exists, it's mixed in 10 dB quieter than the narration.
- One command rebuilds everything: `python demo/record.py`.
- The README and the video description say the narration is an AI voice generated from the script.

---

## Who we're up against (and how we win)
Small pizzerias today stitch several paid tools together:

| Tool | What it does | Starting price |
|---|---|---|
| Toast | POS, plus add-ons for inventory, recipe costing, variance | $0/mo + processing |
| MarketMan | Inventory, purchasing, recipe costing | from $249/mo |
| 7shifts | Scheduling, labor cost, team chat | from $34.99/mo per location |
| MarginEdge | Invoices and food cost | $350/mo per location |
| UKG (Kronos) / CrunchTime | Big-chain labor and back office | enterprise pricing, heavy setup |

**Pizzo's angle:** one simple tool, built only for independent pizza shops. Dough, cheese, game days, staff and deals on one screen, set up in minutes.

## Design references (simplicity, not looks)
Borrow **patterns**, never logos, colors or layouts:
- **Domino's and Pizza Hut ordering sites:** one big action per screen, huge tap targets, progress you can see (the Domino's tracker idea → our dough-plan and order status bars).
- **7shifts:** a schedule grid managers already understand.
- **Toast reports:** one headline number per tile, with detail one tap away.
Rule: any task a manager does daily takes **3 taps or fewer**.

## V3 vision: the fastest pizza back office (after v2 ships)
Goal: everything Kronos-style tools make slow becomes instant.
- **Every page under 1 second**: server-rendered pages, small JavaScript, cached daily numbers.
- **One-tap actions:** approve tonight's order, publish next week's schedule, cover a sick call.
- **Snap a bill:** photo of a supplier invoice → prices update automatically.
- **Sous by voice:** "How much cheese do we need for Sunday?"
- **Works on a bad connection:** the staff portal keeps working offline and syncs later.
- **Auto-schedule:** forecast → suggested schedule that already passes the NY rules; manager just reviews.

---

## Later (not v2)
AI tester agent, other restaurant types, real payroll, POS integrations (Toast, Square, Slice), weather input, SMS, multiple locations, dark mode, React.

---

### Sources
- Pizza cost breakdowns: https://dojobusiness.com/blogs/news/pizza-restaurant-food-cost · https://pizzatoday.com/news/launching-a-mobile-pizzeria-pricing-pizzas-part-11/149689/ · https://thetakeout.com/the-cost-breakdown-of-a-pizza-1835340201
- Cheese as the main cost driver: https://diningalliance.com/?p=20116
- CME block cheese, Nov 2026: https://www.procurementresource.com/news-and-articles/us-cheese-market-cme-block-barrel-spread-inversion
- Pizzeria supply prices (pepperoni, flour): https://thinktank.pmq.com/threads/cost-of-ingredients.17518
- NY minimum wage 2027: https://governor.ny.gov/new-york-state-minimum-wage-2027
- Hospitality Wage Order FAQ: https://dol.ny.gov/hospitality-wage-order-faq
- Meal periods §162: https://www.ebglaw.com/workforce-bulletin/time-is-money-a-quick-wage-hour-tip-on-new-york-meal-and-rest-periods
- NY paid sick leave: https://www.ny.gov/new-york-paid-sick-leave/new-york-paid-sick-leave
- Minors' hours: https://dol.ny.gov/nys-child-labor-law-card-workers-p886
