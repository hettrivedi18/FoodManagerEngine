"""The app's sections. The sidebar, the phone tabs and the More page all come from this list."""
from dataclasses import dataclass
from itertools import groupby


@dataclass(frozen=True)
class Section:
    name: str           # the view's name in pages.py
    path: str
    label: str
    icon: str           # a symbol in templates/_icons.html
    role: str
    group: str = ""     # heading in the sidebar
    tab: str = ""       # short label in the phone tab bar; empty means it's under More
    phase: str = ""     # set while there is no real page: pages.py adds a placeholder
    about: str = ""     # what the placeholder says is coming
    title: str = ""     # page title, if it isn't the label

    @property
    def endpoint(self):
        return f"pages.{self.name}"

    def contains(self, path):
        return path == self.path or path.startswith(self.path + "/")


SECTIONS = [
    Section("today", "/today", "Today", "today", "manager", tab="Today"),
    Section("dough", "/dough", "Dough plan", "dough", "manager", tab="Dough", phase="D",
            about="How many dough balls to make tonight, and whether you have the flour."),
    Section("orders", "/orders", "Orders", "orders", "manager", tab="Orders", phase="D",
            about="Draft, approve and track supplier orders."),
    Section("inventory", "/inventory", "Inventory", "box", "manager", phase="D",
            about="What's on hand, and the cheese check."),
    Section("recipes", "/recipes", "Recipes & costs", "slice", "manager", phase="D",
            about="What each pie costs, from its recipe and the latest prices."),
    Section("bills", "/bills", "Bills", "bill", "manager", phase="D",
            about="Supplier bills, paid and unpaid."),
    Section("staff", "/staff", "Staff", "staff", "manager", "Team", tab="Staff"),
    Section("schedule", "/schedule", "Schedule", "cal", "manager", "Team", phase="E", title="Weekly schedule",
            about="Everyone's shifts for the week, including yours, with hours and rule warnings."),
    Section("requests", "/requests", "Requests", "inbox", "manager", "Team", phase="E",
            about="Sick calls, time off, swaps and pay advances to approve."),
    Section("deals", "/deals", "Deals", "tag", "manager", "Customers", phase="F",
            about="Create deals and check their profit before they go live."),
    Section("complaints", "/complaints", "Complaints", "chat", "manager", "Customers", phase="D",
            about="Log complaints and spot repeats."),

    Section("my_shifts", "/my-shifts", "My shifts", "cal", "staff", tab="Shifts"),
    Section("availability", "/availability", "Availability", "today", "staff", phase="E",
            about="Tell your manager when you can work."),
    Section("my_requests", "/my-requests", "Requests", "inbox", "staff", tab="Requests", phase="E",
            about="Call in sick, ask for time off, swap a shift or ask for a pay advance."),
    Section("my_hours", "/my-hours", "My hours", "clock", "staff", tab="Hours", phase="E",
            about="Your hours, overtime, sick leave and estimated pay."),
    Section("documents", "/documents", "Documents", "orders", "staff", phase="E",
            about="Your work documents in one place."),
    Section("notifications", "/notifications", "Notifications", "bell", "staff", tab="Alerts", phase="E",
            about="Schedule changes and answers to your requests."),
]


def nav_for(role):
    """What the templates need: sections by sidebar group, and the phone tabs."""
    mine = [section for section in SECTIONS if section.role == role]
    return {
        "nav_groups": [(name, list(group)) for name, group in groupby(mine, key=lambda section: section.group)],
        "nav_tabs": [section for section in mine if section.tab],
    }
