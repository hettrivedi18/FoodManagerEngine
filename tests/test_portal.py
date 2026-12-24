"""Staff see only their own shifts, hours, requests, documents and messages."""
import io
import re
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from conftest import MANAGER, NEXT_MONDAY, PASSWORD, STAFF, TODAY, add_shift, staff
from fme.models import Availability, Document, Request, User
from fme.notifications import notify
from fme.requests import ask_pay_advance, ask_swap
from fme.security import set_password
from fme.staff import MAX_FILE_MB, availability

FRIDAY = NEXT_MONDAY + timedelta(days=4)
PDF = b"%PDF-1.7 sample"


def plain(page):
    return " ".join(re.sub(r"<[^>]+>", " ", page).replace("&#39;", "'").split())


@pytest.fixture
def dee(quiet, app, log_in):
    set_password(quiet, quiet.get(User, staff(quiet, "Dee").user_id), PASSWORD)
    quiet.commit()
    return log_in("dee@pizzo.example")


def upload(client, user_id, content=PDF, name="Handbook", filename="a.pdf"):
    return client.post(f"/staff/{user_id}/documents", data={"name": name, "file": (io.BytesIO(content), filename)})


def test_only_my_own_records(quiet, log_in, dee, nine_am):
    add_shift(quiet, "Sam", NEXT_MONDAY, "08:00", "14:00")
    theirs = add_shift(quiet, "Dee", NEXT_MONDAY, "15:00", "21:00")
    request = ask_pay_advance(quiet, staff(quiet, "Dee"), 12_300, "Private reason")
    notify(quiet, staff(quiet, "Dee").user_id, "For Dee only")
    quiet.commit()
    sam = log_in(STAFF)
    for path in ("/my-shifts", "/my-hours", f"/my-hours?week={NEXT_MONDAY}", "/my-requests", "/documents",
                 "/notifications", "/availability"):
        page = sam.get(path).text
        assert not any(secret in page for secret in ("3 PM", "$123", "Private reason", "For Dee only")), path
    assert "8 AM – 2 PM" in sam.get("/my-shifts").text and "3 PM – 9 PM" in dee.get("/my-shifts").text
    assert sam.post("/my-requests/sick", data={"shift_id": theirs.id}).status_code == 400
    for action in ("cancel", "answer"):
        assert sam.post(f"/my-requests/{request.id}/{action}").status_code == 404


def test_my_hours_and_estimated_pay(quiet, log_in, nine_am):
    monday = TODAY - timedelta(days=2)
    add_shift(quiet, "Sam", monday, "08:00", "14:00")                       # 6 h at $19 = $114
    add_shift(quiet, "Sam", monday + timedelta(days=1), "08:00", "14:00")   # $114
    add_shift(quiet, "Sam", TODAY, "08:00", "14:00")                        # in progress
    quiet.commit()
    page = plain(log_in(STAFF).get("/my-hours").text)
    assert "Worked so far: 12 hours" in page and "So far $228.00" in page
    assert "If you work the rest: 18 h $342.00" in page
    assert "An estimate before taxes and tips" in page and "0.4 hours left" in page


def test_availability_form(quiet, log_in):
    sam = log_in(STAFF)
    form = {"can_0": "all", "can_1": "some", "starts_1": "16:00", "ends_1": "01:00", "can_2": "no"}
    assert sam.post("/availability", data=form).status_code == 302
    saved = {day: (row.starts and f"{row.starts:%H:%M}", row.ends and f"{row.ends:%H:%M}")
             for day, row in availability(quiet, staff(quiet, "Sam")).items()}
    assert saved == {0: ("00:00", "00:00"), 1: ("16:00", "01:00"), **{day: (None, None) for day in range(2, 7)}}
    assert sam.post("/availability", data={**form, "ends_1": ""}).status_code == 400
    assert len(quiet.scalars(select(Availability)).all()) == 7
    assert sam.get("/availability").status_code == 200


def test_documents(quiet, log_in, dee):
    maria, sam, sam_id = log_in(MANAGER), log_in(STAFF), staff(quiet, "Sam").user_id
    assert upload(maria, sam_id, name='Hand"book/<b>').status_code == 302
    document = quiet.scalars(select(Document)).one()
    mine = sam.get(f"/documents/{document.id}")
    assert (mine.data, mine.content_type) == (PDF, "application/pdf")
    assert mine.headers["Content-Disposition"].startswith("attachment") and "Handbookb.pdf" in mine.headers[
        "Content-Disposition"]
    assert maria.get(f"/staff/documents/{document.id}").data == PDF
    assert dee.get(f"/documents/{document.id}").status_code == 404
    assert sam.get(f"/staff/documents/{document.id}").status_code == 403
    assert "New document" in sam.get("/notifications").text
    assert maria.post(f"/staff/documents/{document.id}/delete").status_code == 302
    assert sam.get(f"/documents/{document.id}").status_code == 404


def test_only_pdfs_and_photos_up_to_5_mb(app, quiet, log_in):
    app.config["WTF_CSRF_ENABLED"] = False
    maria, sam_id = log_in(MANAGER), staff(quiet, "Sam").user_id
    assert upload(maria, sam_id, b"<script>alert(1)</script>", filename="x.pdf").status_code == 400
    assert upload(maria, sam_id, b"").status_code == 400
    assert upload(maria, sam_id, name="").status_code == 400
    limit = MAX_FILE_MB * 1024 * 1024
    assert upload(maria, sam_id, PDF.ljust(limit, b" ")).status_code == 302
    assert upload(maria, sam_id, PDF.ljust(limit + 1, b" ")).status_code == 400
    assert upload(maria, sam_id, PDF.ljust(limit * 2, b" ")).status_code == 413
    assert maria.post("/goals", data={"sales": "1" * 70_000}).status_code == 413  # other forms stay small


def test_uploads_work_with_csrf_on(app, quiet, log_in):
    maria, sam_id = log_in(MANAGER), staff(quiet, "Sam").user_id
    app.config["WTF_CSRF_ENABLED"] = True
    token = re.search(r'name="csrf_token" value="([^"]+)"', maria.get(f"/staff/{sam_id}").text).group(1)
    data = {"name": "Big", "file": (io.BytesIO(PDF.ljust(1_000_000, b" ")), "a.pdf"), "csrf_token": token}
    assert maria.post(f"/staff/{sam_id}/documents", data=data).status_code == 302
    assert upload(maria, sam_id).status_code == 400  # no token


def test_notifications_badge(quiet, log_in):
    sam = log_in(STAFF)
    notify(quiet, staff(quiet, "Sam").user_id, "Hello")
    quiet.commit()
    assert "Notifications 1 waiting" in plain(sam.get("/more").text)
    assert sam.post("/notifications/read").status_code == 302
    assert "1 waiting" not in plain(sam.get("/more").text) and "Hello" in sam.get("/notifications").text


def test_phones_show_a_dot_on_more_for_the_managers_requests(quiet, log_in):
    maria = log_in(MANAGER)
    assert "something is waiting" not in maria.get("/today").text
    ask_pay_advance(quiet, staff(quiet, "Dee"), 5_000, "")
    quiet.commit()
    assert "something is waiting" in maria.get("/today").text


def test_a_coworker_answers_in_the_app(quiet, log_in, nine_am):
    shift = add_shift(quiet, "Dee", FRIDAY, "15:00", "21:00")
    swap = ask_swap(quiet, staff(quiet, "Dee"), shift, staff(quiet, "Sam"), "", datetime(2026, 12, 23, 14, 0))
    quiet.commit()
    sam = log_in(STAFF)
    page = plain(sam.get("/my-requests").text)
    assert "Can you take this shift? Dee Carter · Fri, Jan 1, 3 PM – 9 PM (Oven)" in page and "Requests 1 waiting" in page
    assert sam.post(f"/my-requests/{swap.id}/answer", data={"answer": "yes"}).status_code == 302
    quiet.expire_all()
    assert quiet.get(Request, swap.id).agreed_at is not None


def test_someone_without_a_profile(quiet, app, log_in):
    new = User(email="new@pizzo.example", name="New Person", role="staff")
    quiet.add(new)
    quiet.flush()
    set_password(quiet, new, PASSWORD)
    quiet.commit()
    browser = log_in("new@pizzo.example")
    for path in ("/my-shifts", "/availability", "/my-requests", "/my-hours", "/documents", "/notifications"):
        assert browser.get(path).status_code == 200, path
    assert "finish your profile" in browser.get("/my-hours").text
