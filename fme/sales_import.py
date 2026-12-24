"""Past sales from a CSV file: read it, match its items to the menu, check it, save it.

A file is saved whole or not at all. Loading it again replaces numbers instead of adding to them.
"""
import csv
import io
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import delete, select

from fme.deals import check_deal_pies
from fme.events import close_day, closed_between
from fme.forecast import WEEKDAYS, retrain
from fme.models import DailySale, DealSale, MenuItem, SalesUpload, utcnow
from fme.security import record_audit
from fme.shop import Problem, show_day

MAX_FILE_MB = 2
MAX_NAMES = 200     # different items in one file
MAX_PIES = 10_000   # of one pie in a day
COLUMNS = ("date", "item", "size", "quantity")
SIZE_WORDS = {"large": {"l", "lg", "lrg", "large", "16", "16in", "16inch"},
              "medium": {"m", "md", "med", "medium", "12", "12in", "12inch"},
              "small": {"s", "sm", "sml", "small"}, "xl": {"xl", "xlarge"}, "xxl": {"xxl", "2xl", "xxlarge"}}
EXTRA_WORDS = {"pizza", "pizzas", "pie", "pies"}


# ---------- Reading ----------

@dataclass
class Row:
    line: int
    day: date
    name: tuple  # (item, size) as written, in lower case
    quantity: int


@dataclass
class Sheet:
    rows: list = field(default_factory=list)
    errors: list = field(default_factory=list)  # [(line, message)]

    @property
    def names(self):
        return sorted({row.name for row in self.rows})


def decode(content):
    if not content:
        raise Problem("Choose a file.")
    if len(content) > MAX_FILE_MB * 1024 * 1024:
        raise Problem(f"The file must be {MAX_FILE_MB} MB or smaller.")
    if b"\0" in content or content.startswith(b"PK"):
        raise Problem("That isn't a CSV file. In your spreadsheet, choose Save as, then CSV.")
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("cp1252", errors="replace")  # what older versions of Excel write


def _day(text):
    try:
        return date.fromisoformat(text) if re.fullmatch(r"\d{4}-\d\d-\d\d", text) else \
            datetime.strptime(text, "%m/%d/%Y" if re.search(r"/\d{4}$", text) else "%m/%d/%y").date()
    except ValueError:
        return None


def _quantity(text):
    text = text.replace(",", "")
    return int(text.partition(".")[0]) if re.fullmatch(r"[0-9]{1,7}(\.0*)?", text) else None


def read(text, today):
    """A Sheet. Raises Problem when it isn't a sales file at all."""
    sheet, lines, newest = Sheet(), csv.reader(io.StringIO(text, newline="")), today - timedelta(days=1)
    try:
        header = [name.strip().lower() for name in next(lines, [])]
        missing = [name for name in COLUMNS if name not in header]
        if missing:
            raise Problem(f"The first line must name the columns date, item, size and quantity. "
                          f"Missing: {', '.join(missing)}.")
        places = [header.index(name) for name in COLUMNS]
        for cells in lines:
            if not any(cell.strip() for cell in cells):
                continue
            day, item, size, quantity = (cells[n].strip() if n < len(cells) else "" for n in places)
            when, count = _day(day), _quantity(quantity)
            wrong = None
            if when is None:
                wrong = f'"{day[:40]}" isn\'t a date. Use {newest} or {newest.month}/{newest.day}/{newest.year}.'
            elif when >= today:
                wrong = f"{show_day(when)}, {when.year} isn't in the past. Sales can go up to yesterday, {show_day(newest)}, {newest.year}."
            elif when.year < 2000:
                wrong = f"{when.year} is too long ago."
            elif not item:
                wrong = "The item is empty."
            elif max(len(item), len(size)) > 120:
                wrong = "The item or size is too long."
            elif count is None:
                wrong = f'"{quantity[:40]}" isn\'t a whole number of pies.'
            elif count > MAX_PIES:
                wrong = f"{count:,} pies in a day is too many."
            if wrong:
                sheet.errors.append((lines.line_num, wrong))
            else:
                sheet.rows.append(Row(lines.line_num, when, (item.lower(), size.lower()), count))
    except csv.Error:
        raise Problem(f"Line {lines.line_num} can't be read. Save the file as CSV again.") from None
    if not sheet.rows and not sheet.errors:
        raise Problem("The file has no sales in it.")
    if len(sheet.names) > MAX_NAMES:
        raise Problem(f"The file has more than {MAX_NAMES} different items. Is the item column right?")
    return sheet


# ---------- Matching ----------

def _words(text):
    """Words without "pizza", and sizes spelled out: 'Lg Cheese Pizza' -> {'large', 'cheese'}"""
    found = set(re.findall(r"[a-z0-9]+", text.lower().replace('"', ""))) - EXTRA_WORDS
    return {next((size for size, ways in SIZE_WORDS.items() if word in ways), word) for word in found}


def menu(session):
    return session.scalars(select(MenuItem).where(MenuItem.active).order_by(MenuItem.id)).all()


def suggest(session, names):
    """{name: menu item id, or None to skip}. A name with no clear match is left out."""
    last = session.scalar(select(SalesUpload).where(SalesUpload.saved_at.is_not(None))
                          .order_by(SalesUpload.saved_at.desc(), SalesUpload.id.desc()).limit(1))
    items, found = menu(session), {}
    known = {item.id for item in items}
    before = {(line["item"], line["size"]): line["menu_item_id"] for line in last.matching} if last else {}
    for name in names:
        if name in before and (before[name] is None or before[name] in known):
            found[name] = before[name]
            continue
        same = [item.id for item in items if _words(item.name) | {item.recipe.size} == _words(" ".join(name))]
        if len(same) == 1:
            found[name] = same[0]
    return found


def matching_of(upload):
    return {(line["item"], line["size"]): line["menu_item_id"] for line in upload.matching}


def set_matching(session, upload, matching):
    known = {item.id for item in menu(session)}
    if any(item_id is not None and item_id not in known for item_id in matching.values()):
        raise Problem("Choose a pie from your menu.")
    upload.matching = [{"item": item, "size": size, "menu_item_id": item_id}
                       for (item, size), item_id in matching.items()]


def start(session, user_id, content, today):
    """Keep a new file until it's saved, in place of any the shop didn't finish."""
    text = decode(content)
    sheet = read(text, today)
    session.execute(delete(SalesUpload).where(SalesUpload.saved_at.is_(None)))
    upload = SalesUpload(user_id=user_id, content=text, matching=[])
    set_matching(session, upload, suggest(session, sheet.names))
    session.add(upload)
    session.flush()
    return upload


# ---------- Checking ----------

@dataclass
class Preview:
    names: list      # (item, size), as in the file
    matching: dict   # name -> menu item id or None; names still to match are left out
    errors: list     # [(line, message)]
    sold: dict = field(default_factory=dict)     # {(day, menu item id): pies} to save
    new: int = 0
    changed: int = 0
    same: int = 0
    missing: list = field(default_factory=list)  # days in between with no sales

    @property
    def unmatched(self):
        return [name for name in self.names if name not in self.matching]

    @property
    def days(self):
        return sorted({day for day, _ in self.sold})

    @property
    def weekdays_off(self):
        """[(weekday, its name, days)] for weekdays that are often missing, like closed Mondays."""
        found = defaultdict(int)
        for day in self.missing:
            found[day.weekday()] += 1
        return [(weekday, WEEKDAYS[weekday], count) for weekday, count in sorted(found.items()) if count >= 3]


def _saved(session, first, last):
    return {(sale.sold_on, sale.menu_item_id): sale for sale in session.scalars(
        select(DailySale).where(DailySale.sold_on.between(first, last)))}


def preview(session, upload, today):
    """What saving would do. Nothing can be saved while there are errors or unmatched names."""
    sheet, matching = read(upload.content, today), matching_of(upload)
    result = Preview(sheet.names, matching, list(sheet.errors))
    totals, lines = defaultdict(int), {}
    for row in sheet.rows:
        if matching.get(row.name) is not None:
            totals[row.day, matching[row.name]] += row.quantity
            lines.setdefault(row.day, row.line)
    if not totals:
        if not result.unmatched and not result.errors:
            result.errors.append((None, "Every item is skipped, so there is nothing to save."))
        return result
    first, last = min(lines), max(lines)
    saved, closed = _saved(session, first, last), closed_between(session, first, last)
    saved_days = {day for day, _ in saved}

    # A day of only zeros wasn't a day of sales, unless it corrects numbers that were saved before.
    open_days = {day for (day, _), count in totals.items() if count or day in saved_days}
    # Exports often leave out pies that sold none. Those count as 0 from the pie's first day in the file.
    starts = {}
    for day, item_id in totals:
        starts[item_id] = min(day, starts.get(item_id, day))
    for day in sorted(open_days):
        if day in closed:
            if any(totals.get((day, item_id)) for item_id in starts):
                result.errors.append((lines[day], f"{show_day(day)} is marked closed, but the file has sales. "
                                                  "Open it again in Events, or remove the sales."))
            continue
        for item_id, start_day in starts.items():
            key = day, item_id
            if key in totals:
                result.sold[key] = totals[key]
            elif day >= start_day and key not in saved:
                result.sold[key] = 0
    for key, count in result.sold.items():
        if key not in saved:
            result.new += 1
        elif saved[key].quantity == count:
            result.same += 1
        else:
            result.changed += 1
    result.missing = [day for n in range((last - first).days + 1) if (day := first + timedelta(days=n))
                      not in open_days and day not in closed and day not in saved_days]

    orders = defaultdict(dict)
    for row in session.scalars(select(DealSale).where(DealSale.sold_on.between(first, last))):
        orders[row.sold_on][row.deal_id] = row.quantity
    for day, by_deal in orders.items():
        after = {item_id: sale.quantity for (when, item_id), sale in saved.items() if when == day}
        after |= {item_id: count for (when, item_id), count in result.sold.items() if when == day}
        try:
            check_deal_pies(session, by_deal, after)
        except Problem as problem:
            result.errors.append((lines.get(day), f"{show_day(day)}: {problem}"))
    result.errors.sort(key=lambda error: error[0] or 0)
    return result


# ---------- Saving ----------

def save(session, upload, closed_days, user_id, today):
    """Save the file, mark the days picked as closed, and retrain."""
    found = preview(session, upload, today)
    if found.unmatched:
        raise Problem("Match every item, or skip it.")
    if found.errors:
        raise Problem("Fix the file, then upload it again. Nothing was saved.")
    if not set(closed_days) <= set(found.missing):
        raise Problem("Only days without sales can be marked closed.")
    saved = _saved(session, found.days[0], found.days[-1]) if found.days else {}
    for (day, item_id), count in found.sold.items():
        if (day, item_id) in saved:
            saved[day, item_id].quantity = count
        else:
            session.add(DailySale(menu_item_id=item_id, sold_on=day, quantity=count))
    session.flush()
    for day in sorted(closed_days):
        close_day(session, day, "Closed")
    upload.content, upload.saved_at = None, utcnow()
    record_audit(session, user_id, "sales_imported", new=found.new, changed=found.changed)
    retrain(session, today)
    return found
