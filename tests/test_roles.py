"""Every route is checked, so a new page must be added to a list here to be open to anyone but managers."""
from conftest import MANAGER, STAFF

PUBLIC = {"static", "auth.login", "auth.forgot_password", "auth.accept_invite", "auth.reset_password"}
ANY_USER = {"pages.home", "pages.more", "auth.logout"}
STAFF_ONLY = {"pages.my_shifts", "pages.availability", "pages.my_requests", "pages.my_hours",
              "pages.documents", "pages.notifications"}


def visits(app, skip):
    """(endpoint, method, path) for every route not in `skip`."""
    adapter = app.url_map.bind("localhost")
    for rule in app.url_map.iter_rules():
        if rule.endpoint not in skip:
            path = adapter.build(rule.endpoint, {name: 1 for name in rule.arguments})
            for method in rule.methods - {"HEAD", "OPTIONS"}:
                yield rule.endpoint, method, path


def test_logged_out_visitors_only_reach_public_pages(app, client):
    checked = list(visits(app, PUBLIC))
    assert len(checked) >= 7
    for endpoint, method, path in checked:
        reply = client.open(path, method=method)
        assert (reply.status_code, reply.location) == (302, "/login"), endpoint


def test_staff_are_blocked_from_manager_pages(app, log_in):
    sam = log_in(STAFF)
    checked = list(visits(app, PUBLIC | ANY_USER | STAFF_ONLY))
    assert {endpoint for endpoint, *_ in checked} >= {"pages.today", "pages.staff", "pages.invite", "pages.staff_link"}
    for endpoint, method, path in checked:
        assert sam.open(path, method=method).status_code == 403, endpoint


def test_managers_reach_their_pages(log_in):
    maria = log_in(MANAGER)
    assert maria.get("/today").status_code == maria.get("/staff").status_code == 200


def test_staff_page_lists_only_this_shop(log_in, other_shop):
    page = log_in(MANAGER).get("/staff").text
    assert "Sam Rivera" in page and "other.example" not in page
