"""Made-up numbers for the parts of Today that aren't real yet: Phase E replaces the crew and
the Requests badge, Phase F the deal. The page labels each one as a sample."""

WAITING = {"requests": 2}  # badges in the sidebar, by section name


def today():
    return {
        "crew": [
            {"name": "Ana", "job": "Pizza maker", "time": "10 AM – 4 PM"},
            {"name": "Leo", "job": "Oven", "time": "10 AM – 6 PM"},
            {"name": "Sam", "job": "Cashier", "time": "11 AM – 5 PM"},
            {"name": "Dev", "job": "Delivery", "time": "11 AM – 7 PM"},
        ],
        "deal": {
            "title": "2 large pepperoni for $30", "ends": "Sunday", "sold": 46, "food_cost": "27.1%",
            "note": "Full price pepperoni runs 20.3%. Still profitable at this volume.",
        },
    }
