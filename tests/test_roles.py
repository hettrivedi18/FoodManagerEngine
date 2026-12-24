"""Every route is checked, so a new page must be added to a list here to be open to anyone but managers."""
from conftest import END_DATE, MANAGER, STAFF
from fme.db import admin_session
from fme.models import (
    Bill, Complaint, Deal, Document, DoughBatch, MorningBrief, Order, Request, SalesUpload, Schedule, Shift,
    StaffProfile, Supplier, utcnow,
)

PUBLIC = {"static", "auth.login", "auth.forgot_password", "auth.accept_invite", "auth.reset_password",
          "public.deals_json"}
ANY_USER = {"pages.home", "pages.more", "auth.logout"}
STAFF_ONLY = {"pages.my_shifts", "pages.availability", "pages.my_requests", "pages.my_hours",
              "pages.documents", "pages.notifications", "pages.log_complaint", "pages.staff_complaint",
              "pages.save_availability", "pages.call_in_sick", "pages.ask_time_off", "pages.ask_swap",
              "pages.ask_pay_advance", "pages.answer_swap", "pages.cancel_request", "pages.my_document",
              "pages.read_notifications", "pages.ask_pickup"}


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
    assert {endpoint for endpoint, *_ in checked} >= {
        "pages.today", "pages.staff", "pages.invite", "pages.staff_link", "pages.forecast", "pages.forecast_week",
        "pages.sales_upload", "pages.upload_sales", "pages.sales_preview", "pages.save_sales_upload", "pages.save_holidays"}
    for endpoint, method, path in checked:
        assert sam.open(path, method=method).status_code == 403, endpoint


def test_managers_are_blocked_from_staff_pages(app, log_in):
    maria = log_in(MANAGER)
    for endpoint, method, path in visits(app, PUBLIC | ANY_USER):
        if endpoint in STAFF_ONLY:
            assert maria.open(path, method=method).status_code == 403, endpoint


def test_managers_reach_their_pages(log_in):
    maria = log_in(MANAGER)
    assert maria.get("/today").status_code == maria.get("/staff").status_code == 200


def test_staff_page_lists_only_this_shop(log_in, other_shop):
    page = log_in(MANAGER).get("/staff").text
    assert "Sam Rivera" in page and "other.example" not in page


def test_another_shops_rows_are_not_found(engine, log_in, other_shop):
    with admin_session(engine) as session:
        shop = other_shop[0]
        supplier = Supplier(restaurant_id=shop, name="Theirs")
        session.add(supplier)
        session.flush()
        order = Order(restaurant_id=shop, supplier_id=supplier.id)
        bill = Bill(restaurant_id=shop, supplier_id=supplier.id, total_cents=100, billed_on=END_DATE)
        batch = DoughBatch(restaurant_id=shop, made_on=END_DATE, size="large", balls=5, balls_left=5)
        session.add_all([order, bill, batch, Complaint(
            restaurant_id=shop, user_id=other_shop[1], kind="cold", channel="phone", note="Their complaint",
            happened_at=utcnow())])
        session.commit()
        order_id, bill_id, batch_id, supplier_id = order.id, bill.id, batch.id, supplier.id
    maria = log_in(MANAGER)
    assert maria.get(f"/orders/{order_id}").status_code == 404
    for path in (f"/orders/{order_id}/lines", f"/orders/{order_id}/advance", f"/orders/{order_id}/delete",
                 f"/bills/{bill_id}/paid", f"/dough/batches/{batch_id}/left", f"/dough/batches/{batch_id}/toss"):
        assert maria.post(path, data={"to": "approved", "left": 0}).status_code == 404, path
    assert maria.post("/orders", data={"supplier_id": supplier_id}).status_code == 400
    assert "Theirs" not in maria.get("/orders").text + maria.get("/bills").text
    assert "Their complaint" not in maria.get("/complaints").text


def test_another_shops_deals_and_briefs_are_not_found(engine, log_in, other_shop):
    with admin_session(engine) as session:
        theirs = [Deal(restaurant_id=other_shop[0], title="Theirs", items=[], price_cents=100, starts_on=END_DATE,
                       ends_on=END_DATE, weekdays=[0]),
                  MorningBrief(restaurant_id=other_shop[0], brief_date=END_DATE, lines=[], created_at=utcnow())]
        session.add_all(theirs)
        session.commit()
        deal_id, brief_id = (row.id for row in theirs)
    maria = log_in(MANAGER)
    assert maria.get(f"/today/briefs/{brief_id}").status_code == maria.get(f"/deals/{deal_id}").status_code == 404
    for action in ("edit", "live", "end", "delete"):
        assert maria.post(f"/deals/{deal_id}/{action}").status_code == 404, action
    assert "Theirs" not in maria.get("/deals").text


def test_another_shops_staff_records_are_not_found(engine, log_in, other_shop):
    shop, _, their_user = other_shop
    with admin_session(engine) as session:
        profile = StaffProfile(restaurant_id=shop, user_id=their_user, job="oven", hourly_wage_cents=1800,
                               hired_on=END_DATE)
        week = Schedule(restaurant_id=shop, week_start=END_DATE)
        session.add_all([profile, week])
        session.flush()
        shift = Shift(restaurant_id=shop, schedule_id=week.id, job="oven", starts_at=utcnow(), ends_at=utcnow())
        ask = Request(restaurant_id=shop, staff_profile_id=profile.id, coworker_id=profile.id, kind="swap")
        file = Document(restaurant_id=shop, staff_profile_id=profile.id, name="Theirs", content_type="image/png",
                        content=b"x")
        session.add_all([shift, ask, file])
        session.commit()
        profile_id, shift_id, ask_id, file_id = profile.id, shift.id, ask.id, file.id
    maria, sam = log_in(MANAGER), log_in(STAFF)
    for path in (f"/staff/{their_user}", f"/staff/documents/{file_id}", f"/schedule/shifts/{shift_id}"):
        assert maria.get(path).status_code == 404, path
    person = {"staff_profile_id": profile_id}
    for path in (f"/staff/{their_user}", f"/staff/{their_user}/deactivate", f"/staff/{their_user}/documents",
                 f"/staff/documents/{file_id}/delete", f"/schedule/shifts/{shift_id}/delete",
                 f"/schedule/shifts/{shift_id}/sent-home", f"/schedule/shifts/{shift_id}/cover"):
        assert maria.post(path, data={**person, "name": "x"}).status_code == 404, path
    assert maria.post(f"/requests/{ask_id}", data={"answer": "approve"}).status_code == 404
    assert maria.post("/schedule/shifts/new", data=person).status_code == 400
    assert sam.get(f"/documents/{file_id}").status_code == 404
    for path in (f"/my-requests/{ask_id}/answer", f"/my-requests/{ask_id}/cancel", f"/my-shifts/{shift_id}/pick-up"):
        assert sam.post(path).status_code == 404, path


def test_another_shops_sales_upload_is_not_found(engine, log_in, other_shop):
    with admin_session(engine) as session:
        theirs = SalesUpload(restaurant_id=other_shop[0], user_id=other_shop[1], matching=[],
                             content="date,item,size,quantity\n2026-12-01,Theirs,Large,5\n")
        session.add(theirs)
        session.commit()
        upload_id = theirs.id
    maria = log_in(MANAGER)
    assert maria.get(f"/forecast/upload/{upload_id}").status_code == 404
    for path in (f"/forecast/upload/{upload_id}", f"/forecast/upload/{upload_id}/delete"):
        assert maria.post(path).status_code == 404, path
