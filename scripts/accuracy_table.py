"""How far off each shop's forecasts were, for the README's table. Reads only, saves nothing.

    python -m scripts.accuracy_table pizzo pizzo-test-kitchen

Scores up to four periods of 28 days. The app's row uses the method it would have picked on the morning
each period began, from the tests it could run by then, so the choice never saw the days it's scored on.
"""
import argparse
from collections import Counter

from fme.db import make_engine, shop_session
from fme.forecast import History, misses, periods_to_test, worth_testing
from fme.shop import find_shop, show_day, shop_today


def scores(history):
    """([(label, per pie, per size, whole shop)], the periods, what the app picked in each)."""
    periods, rows = periods_to_test(history), []
    picked = [past.choice for past, _ in periods]
    for label, choices in [("The app's pick", picked)] + [(choice.label, [choice] * len(periods)) for choice in worth_testing(periods)]:
        parts = [misses(history, past, days, choice) for (past, days), choice in zip(periods, choices)]
        rows.append((label, *(sum(kind) / len(kind) for kind in (sum(part, []) for part in zip(*parts)))))
    return rows, periods, picked


def main():
    parser = argparse.ArgumentParser(description="Forecast accuracy by method.")
    parser.add_argument("slugs", nargs="+", metavar="shop")
    for slug in parser.parse_args().slugs:
        shop = find_shop(make_engine(), slug)
        if shop is None:
            raise SystemExit(f"No shop is called {slug}.")
        with shop_session(make_engine(), shop.id) as session:
            today = shop_today(session)
            history = History(session, today, today)
            history.runs = []  # pick again, instead of using a saved choice
            rows, periods, picked = scores(history) if periods_to_test(history) else ([], [], [])
            print(f"\n{shop.name}")
            if not periods:
                print("Not enough sales to test.")
                continue
            days = sorted(day for _, period in periods for day in period)
            sold = sum(history.total.sold[day] for day in days) / len(days)
            print(f"{show_day(days[0])} to {show_day(days[-1])}, {len(periods)} periods, about {sold:.0f} pies a day. "
                  f"Picked: {', '.join(f'{choice.label} x{n}' for choice, n in Counter(picked).items())}\n")
            print("| Method | Per pie | Per size | Whole shop |\n|---|---|---|---|")
            for label, *maes in rows:
                print(f"| {label} | " + " | ".join(f"{mae:.2f}" for mae in maes) + " |")


if __name__ == "__main__":
    main()
