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
    Section("forecast", "/forecast", "Forecast", "chart", "manager"),
    Section("dough", "/dough", "Dough plan", "dough", "manager", tab="Dough"),
    Section("events", "/events", "Events", "today", "manager", title="Events & closed days"),
    Section("orders", "/orders", "Orders", "orders", "manager", tab="Orders"),
    Section("inventory", "/inventory", "Inventory", "box", "manager"),
    Section("recipes", "/recipes", "Recipes & costs", "slice", "manager"),
    Section("bills", "/bills", "Bills", "bill", "manager"),
    Section("goals", "/goals", "Goals", "goal", "manager"),
    Section("alerts", "/alerts", "Notifications", "bell", "manager"),
    Section("staff", "/staff", "Staff", "staff", "manager", "Team", tab="Staff"),
    Section("schedule", "/schedule", "Schedule", "cal", "manager", "Team", title="Weekly schedule"),
    Section("requests", "/requests", "Requests", "inbox", "manager", "Team"),
    Section("deals", "/deals", "Deals", "tag", "manager", "Customers"),
    Section("complaints", "/complaints", "Complaints", "chat", "manager", "Customers"),

    Section("my_shifts", "/my-shifts", "My shifts", "cal", "staff", tab="Shifts"),
    Section("availability", "/availability", "Availability", "today", "staff"),
    Section("my_requests", "/my-requests", "Requests", "inbox", "staff", tab="Requests"),
    Section("my_hours", "/my-hours", "My hours", "clock", "staff", tab="Hours"),
    Section("log_complaint", "/log-complaint", "Log a complaint", "chat", "staff"),
    Section("documents", "/documents", "Documents", "orders", "staff"),
    Section("notifications", "/notifications", "Notifications", "bell", "staff", tab="Alerts"),
]


def nav_for(role):
    """What the templates need: sections by sidebar group, and the phone tabs."""
    mine = [section for section in SECTIONS if section.role == role]
    return {
        "nav_groups": [(name, list(group)) for name, group in groupby(mine, key=lambda section: section.group)],
        "nav_tabs": [section for section in mine if section.tab],
    }
