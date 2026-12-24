"""Made-up numbers for the Today page. Phases D, E and F replace them with real data."""

WAITING = {"requests": 2}  # badges in the sidebar, by section name


def today():
    return {
        "date": "Thursday, December 24",
        "brief": {
            "time": "9:00 AM",
            # `section` is where the button goes.
            "items": [
                {"tone": "tomato", "title": "Mozzarella is short for Saturday.",
                 "text": "22 lb on hand, 31 lb needed.",
                 "action": "Add to order", "section": "orders", "primary": True},
                {"tone": "tomato", "title": "Jake called in sick tonight.",
                 "text": "Ana and Leo are free and won't go into overtime.",
                 "action": "Ask for cover", "section": "schedule"},
                {"tone": "basil", "title": "Make 84 large + 40 medium dough balls tonight",
                 "text": "for Saturday.", "action": "See dough plan", "section": "dough"},
                {"tone": "lake", "title": '3 "cold pizza" complaints this week,',
                 "text": "all delivery orders after 8 PM.",
                 "action": "View complaints", "section": "complaints"},
                {"tone": "saffron", "title": "12 dough balls from Monday expire today.",
                 "text": "Use them for lunch slices.", "action": "Mark as used", "section": "dough"},
            ],
        },
        # `fill` and `mark` are percentages of the bar: the result and the goal.
        "goals": {
            "date": "Wednesday, Dec 23",
            "items": [
                {"name": "Sales", "value": "$2,140", "goal": "$2,000", "hit": True, "fill": 100, "mark": 93},
                {"name": "Food cost", "value": "27%", "goal": "26% or less", "hit": False, "miss": "1 pt over",
                 "fill": 77, "mark": 74},
                {"name": "Labor cost", "value": "24%", "goal": "28% or less", "hit": True, "fill": 69, "mark": 80},
                {"name": "Waste", "value": "$38", "goal": "$50 or less", "hit": True, "fill": 63, "mark": 83},
            ],
        },
        "sales": {
            "days": [
                {"day": "Fri", "pies": 182, "forecast": False},
                {"day": "Sat", "pies": 204, "forecast": False},
                {"day": "Sun", "pies": 171, "forecast": False},
                {"day": "Mon", "pies": 96, "forecast": False},
                {"day": "Tue", "pies": 104, "forecast": False},
                {"day": "Wed", "pies": 112, "forecast": False},
                {"day": "Thu", "pies": 118, "forecast": True, "tag": "Today"},
                {"day": "Fri", "pies": 186, "forecast": True},
                {"day": "Sat", "pies": 209, "forecast": True},
                {"day": "Sun", "pies": 238, "forecast": True, "tag": "Bills game"},
                {"day": "Mon", "pies": 101, "forecast": True},
            ],
            "headline": "Sunday looks like your biggest day:",
            "why": "about 238 pies, +40% because of the Bills home game.",
        },
        "dough": {
            "for_day": "Saturday", "large": 84, "medium": 40,
            "flour_need": 89, "flour_have": 61, "order": "Add 1 × 50 lb bag to order",
        },
        "cheese": {
            "recipe_lb": 300, "used_lb": 318, "cost": "$47",
            "tip": "Most of it on Friday night. Check portion scales on the line.",
        },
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
