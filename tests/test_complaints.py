from datetime import datetime, time, timedelta

import pytest
from sqlalchemy import select

from conftest import MANAGER, STAFF, TODAY, user
from fme.complaints import log_complaint, repeats
from fme.models import Complaint
from fme.shop import Problem


@pytest.fixture
def log(engine, quiet, nine_am):
    sam = user(engine, STAFF).id

    def log(days_ago, hour, kind="cold", channel="delivery_app"):
        log_complaint(quiet, sam, kind, channel, datetime.combine(TODAY - timedelta(days=days_ago), time(hour, 30)))
    return log


def test_three_cold_deliveries_after_8_pm_are_one_line(quiet, log):
    log(1, 20), log(3, 21), log(6, 22)
    log(7, 20)  # day 8, counting today
    log(1, 20, "late")
    assert repeats(quiet, TODAY) == [(3, "Cold pizza", "all delivery app after 8 PM")]


def test_a_pattern_is_only_named_when_all_share_it(quiet, log):
    log(1, 12), log(1, 20)
    assert repeats(quiet, TODAY) == [(2, "Cold pizza", "all delivery app")]
    log(1, 21, channel="phone")
    assert repeats(quiet, TODAY) == [(3, "Cold pizza", "")]


def test_stored_in_utc(quiet, log):
    log(1, 20)
    assert quiet.scalar(select(Complaint.happened_at)) == datetime(2026, 12, 23, 1, 30)


def test_refused_complaints(log):
    for wrong in (lambda: log(0, 10), lambda: log(1, 10, kind="ghosts"), lambda: log(1, 10, channel="fax")):
        with pytest.raises(Problem):
            wrong()


def test_staff_log_and_managers_read(quiet, log_in, nine_am):
    form = {"kind": "cold", "channel": "phone", "happened_at": "2026-12-22T20:15", "note": "<b>Order 12</b>"}
    sam, maria = log_in(STAFF), log_in(MANAGER)
    assert sam.post("/log-complaint", data=form).status_code == 302
    page = maria.get("/complaints").text
    assert "&lt;b&gt;Order 12" in page and "logged by Sam Rivera" in page and "Tue, Dec 22, 8:15 PM" in page
    assert "Order 12" not in sam.get("/log-complaint").text
    assert sam.post("/log-complaint", data={**form, "happened_at": "soon"}).status_code == 400
