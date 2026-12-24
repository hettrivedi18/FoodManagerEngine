"""Make a year of outside sales to test the Forecast tab's upload with: data/test/pizzaplace_2026.csv

    pip install -r demo/requirements.txt
    python scripts/make_pizzaplace_csv.py

The sales are `pizzaplace` from the great_tables package: 2015 at an invented pizza place. Its makers
call it a synthetic dataset, so it's data this project didn't make, but not a real shop's sales.
"""
import csv
from collections import Counter
from datetime import date
from pathlib import Path

from great_tables.data import pizzaplace

YEARS = 11  # 2015 and 2026 have the same calendar, so weekdays and holidays stay in place
SIZES = {"S": "Small", "M": "Medium", "L": "Large", "XL": "XL", "XXL": "XXL"}
OUTPUT = Path(__file__).resolve().parent.parent / "data" / "test" / "pizzaplace_2026.csv"


def item_name(name):
    """classic_dlx -> Classic Dlx"""
    return name.replace("_", " ").title()


def daily_sales(before):
    """[(date, item, size, quantity)] for the days before `before`, in order."""
    sold = Counter()
    for day, name, size in zip(pizzaplace["date"], pizzaplace["name"], pizzaplace["size"]):
        day = date.fromisoformat(str(day)[:10])
        day = day.replace(year=day.year + YEARS)
        if day < before:
            sold[day, item_name(name), SIZES[size]] += 1
    return [(*key, quantity) for key, quantity in sorted(sold.items())]


def menu():
    """{(item, size): average price in dollars}, for scripts/make_test_kitchen.py."""
    prices = pizzaplace.groupby(["name", "size"], observed=True)["price"].mean()
    return {(item_name(name), SIZES[size]): price for (name, size), price in prices.items()}


def main():
    rows = daily_sales(before=date.today())
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(("date", "item", "size", "quantity"))
        writer.writerows(rows)
    print(f"{OUTPUT}: {sum(row[3] for row in rows):,} pizzas in {len(rows):,} lines, {rows[0][0]} to {rows[-1][0]}")


if __name__ == "__main__":
    main()
