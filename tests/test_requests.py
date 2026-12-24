"""Sick calls and who can cover, time off, swaps and pay advances."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from conftest import MANAGER, NEXT_MONDAY, STAFF, TODAY, add_shift, clock_time, messages, staff
from fme.models import Request
from fme.requests import (
    answer_swap, ask_pay_advance, ask_swap, ask_time_off, call_in_sick, cancel, decide, waiting_count,
)
from fme.pay import sick_balance
from fme.schedule import cover, covers, week_view
from fme.shop import Problem
from fme.staff import ALL_DAY, set_availability

NOW = datetime(2026, 12, 23, 14, 0)
FRIDAY = NEXT_MONDAY + timedelta(days=4)


def names(found):
    return [cover.profile.user.name.split()[0] for cover in found]


@pytest.fixture
def sick(quiet):
    """Dee called in sick for Friday, 2 to 10 PM with a 45 minute break: 7.25 hours."""
    shift = add_shift(quiet, "Dee", FRIDAY, "14:00", "22:00", rest=45)
    return shift, call_in_sick(quiet, staff(quiet, "Dee"), shift, "Fever", NOW)


def test_a_sick_call_marks_the_shift_needs_cover(quiet, sick):
    shift, request = sick
    assert (shift.staff_profile_id, shift.called_out_id) == (None, staff(quiet, "Dee").id)
    assert week_view(quiet, NEXT_MONDAY).open[FRIDAY] == [shift]
    assert waiting_count(quiet) == 1
    assert request.sick_minutes == 0  # nothing earned yet
    with pytest.raises(Problem, match="can't be denied"):
        decide(quiet, request, False, None, NOW)

    cover(quiet, shift, staff(quiet, "Sam"), None, NOW)
    assert (request.status, waiting_count(quiet)) == ("approved", 0)
    assert messages(quiet, "Sam") == ["New shift: Fri, Jan 1, 2 PM – 10 PM (Oven)."]
    with pytest.raises(Problem, match="already has"):
        cover(quiet, shift, staff(quiet, "Jo"), None, NOW)


def test_exactly_40_hours_is_fine_and_more_is_not(quiet, sick):
    shift, _ = sick
    for day in range(4):
        add_shift(quiet, "Sam", NEXT_MONDAY + timedelta(days=day), "08:00", "16:00")
        add_shift(quiet, "Jo", NEXT_MONDAY + timedelta(days=day), "08:00", "16:00")
    add_shift(quiet, "Sam", FRIDAY + timedelta(days=1), "08:00", "08:45")  # 32.75 + 7.25 = 40
    add_shift(quiet, "Jo", FRIDAY + timedelta(days=1), "08:00", "09:15")   # 40.5
    found = {cover.profile.user.name.split()[0]: cover.minutes for cover in covers(quiet, shift)}
    assert found["Sam"] == 2400 and "Jo" not in found


def test_covers_are_free_available_and_allowed(quiet, sick):
    shift, _ = sick
    assert set(names(covers(quiet, shift))) == {"Sam", "Jo", "Priya", "Marcus", "Ana", "Maria"}  # not Dee
    staff(quiet, "Ana").user.active = False
    add_shift(quiet, "Sam", FRIDAY, "13:00", "15:00")
    set_availability(quiet, staff(quiet, "Jo"), {4: (clock_time("12:00"), clock_time("21:00"))})
    set_availability(quiet, staff(quiet, "Maria"), {4: ALL_DAY})
    decide(quiet, ask_time_off(quiet, staff(quiet, "Marcus"), FRIDAY, FRIDAY, "", TODAY), True, None, NOW)
    for day in range(3):  # 12 h, and 2 more days of 7 h = 26: Friday would make 33.25, over a minor's 28
        add_shift(quiet, "Priya", NEXT_MONDAY + timedelta(days=day), "17:00", "21:00")
    for day in (5, 6):
        add_shift(quiet, "Priya", NEXT_MONDAY + timedelta(days=day), "12:00", "19:00")
    found = covers(quiet, shift)
    assert names(found) == ["Maria"] and found[0].asked


def test_same_job_comes_first(quiet, sick):
    staff(quiet, "Priya").job = "oven"
    quiet.flush()
    found = covers(quiet, sick[0])
    assert names(found)[:2] == ["Priya", "Sam"] and not found[0].asked  # Sam also works oven
    assert [each.same_job for each in found[:3]] == [True, True, False]


def test_sick_leave_is_earned_used_and_kept(quiet):
    for week in range(3):  # 90 hours
        for day in range(5):
            add_shift(quiet, "Dee", NEXT_MONDAY - timedelta(weeks=week + 3) + timedelta(days=day), "14:00", "20:00")
    dee = staff(quiet, "Dee")
    assert sick_balance(quiet, dee, NOW) == 180
    request = call_in_sick(quiet, dee, add_shift(quiet, "Dee", TODAY, "14:00", "16:00"), "", NOW)
    assert (request.sick_minutes, sick_balance(quiet, dee, NOW)) == (120, 60)
    request = call_in_sick(quiet, dee, add_shift(quiet, "Dee", FRIDAY, "14:00", "20:00"), "", NOW)
    assert (request.sick_minutes, sick_balance(quiet, dee, NOW)) == (60, 0)
    assert sick_balance(quiet, dee, datetime(2027, 1, 20)) == 0


def test_only_your_own_coming_shifts(quiet):
    past = add_shift(quiet, "Dee", TODAY - timedelta(days=1), "14:00", "20:00")
    draft = add_shift(quiet, "Dee", FRIDAY, "14:00", "20:00", publish=False)
    for name, shift in (("Dee", past), ("Dee", draft), ("Sam", past)):
        with pytest.raises(Problem):
            call_in_sick(quiet, staff(quiet, name), shift, "", NOW)


def test_time_off(quiet):
    dee = staff(quiet, "Dee")
    for first, last in ((TODAY - timedelta(days=1), TODAY), (FRIDAY, NEXT_MONDAY), (TODAY, TODAY + timedelta(days=400))):
        with pytest.raises(Problem):
            ask_time_off(quiet, dee, first, last, "", TODAY)
    request = ask_time_off(quiet, dee, NEXT_MONDAY, FRIDAY, "", TODAY)
    decide(quiet, request, False, None, NOW)
    assert messages(quiet, "Dee") == ["Time off, Dec 28 – Jan 1: denied."]
    with pytest.raises(Problem, match="already answered"):
        decide(quiet, request, True, None, NOW)


def test_a_swap_needs_the_coworker_then_the_manager(quiet):
    shift, dee, jo = add_shift(quiet, "Dee", FRIDAY, "14:00", "20:00"), staff(quiet, "Dee"), staff(quiet, "Jo")
    swap = ask_swap(quiet, dee, shift, jo, "", NOW)
    assert waiting_count(quiet) == 0 and "asks you to take" in messages(quiet, "Jo")[0]
    with pytest.raises(Problem, match="hasn't agreed"):
        decide(quiet, swap, True, None, NOW)
    with pytest.raises(Problem):
        ask_swap(quiet, dee, shift, staff(quiet, "Sam"), "", NOW)
    with pytest.raises(Problem):
        answer_swap(quiet, staff(quiet, "Sam"), swap, True, NOW)
    answer_swap(quiet, jo, swap, True, NOW)
    assert waiting_count(quiet) == 1 and shift.staff_profile_id == dee.id
    decide(quiet, swap, True, None, NOW)
    assert (shift.staff_profile_id, swap.status) == (jo.id, "approved")


def test_a_coworker_can_say_no(quiet):
    shift = add_shift(quiet, "Dee", FRIDAY, "14:00", "20:00")
    swap = ask_swap(quiet, staff(quiet, "Dee"), shift, staff(quiet, "Jo"), "", NOW)
    answer_swap(quiet, staff(quiet, "Jo"), swap, False, NOW)
    assert swap.status == "denied" and "Jo Kowalski can't take" in messages(quiet, "Dee")[0]


def test_a_swap_cannot_double_book(quiet):
    shift = add_shift(quiet, "Dee", FRIDAY, "14:00", "20:00")
    swap = ask_swap(quiet, staff(quiet, "Dee"), shift, staff(quiet, "Jo"), "", NOW)
    answer_swap(quiet, staff(quiet, "Jo"), swap, True, NOW)
    add_shift(quiet, "Jo", FRIDAY, "18:00", "22:00")
    with pytest.raises(Problem, match="already works"):
        decide(quiet, swap, True, None, NOW)


def test_pay_advance_and_cancelling(quiet):
    dee = staff(quiet, "Dee")
    for amount in (0, 200_001):
        with pytest.raises(Problem):
            ask_pay_advance(quiet, dee, amount, "")
    request = ask_pay_advance(quiet, dee, 10_000, "Car")
    with pytest.raises(Problem, match="already have"):
        ask_pay_advance(quiet, dee, 5_000, "")
    cancel(quiet, dee, request)
    assert quiet.scalars(select(Request)).all() == []
    decide(quiet, ask_pay_advance(quiet, dee, 10_000, ""), True, None, NOW)
    assert messages(quiet, "Dee") == ["Pay advance, $100.00: approved."]


def test_from_the_phone_to_the_manager(quiet, log_in, nine_am):
    shift = add_shift(quiet, "Sam", FRIDAY, "14:00", "20:00")
    quiet.commit()
    sam, maria = log_in(STAFF), log_in(MANAGER)
    assert sam.post("/my-requests/sick", data={"shift_id": shift.id}).status_code == 302
    assert sam.post("/my-requests/sick", data={"shift_id": shift.id}).status_code == 400  # a double tap
    page = maria.get("/requests").text
    assert 'waiting</span></span>' in page  # the badge shows on this page too
    assert "Sam Rivera" in page and "Give to " in page and "Sick call, Fri, Jan 1" in page
    assert maria.post(f"/schedule/shifts/{shift.id}/cover",
                      data={"staff_profile_id": staff(quiet, "Dee").id}).status_code == 302
    assert "Nothing is waiting." in maria.get("/requests").text
    sam.post("/my-requests/pay-advance", data={"amount": "50"})
    ask = quiet.scalar(select(Request.id).where(Request.kind == "pay_advance"))
    assert maria.post(f"/requests/{ask}", data={"answer": "maybe"}).status_code == 400
    assert maria.post(f"/requests/{ask}", data={"answer": "approve"}).status_code == 302
    assert "Pay advance, $50.00: approved." in sam.get("/notifications").text
