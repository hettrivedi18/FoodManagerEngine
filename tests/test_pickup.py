"""Open shifts: staff ask to pick one up, and the manager decides."""
import re
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from conftest import MANAGER, NEXT_MONDAY, PASSWORD, STAFF, TODAY, add_shift, clock_time, messages, staff
from fme.models import Request, Shift, User
from fme.requests import ask_pickup, ask_time_off, call_in_sick, decide, open_shifts
from fme.schedule import cover, delete_shift, save_shift
from fme.security import set_password
from fme.shop import Problem
from fme.staff import ALL_DAY, set_availability

NOW = datetime(2026, 12, 23, 14, 0)
FRIDAY = NEXT_MONDAY + timedelta(days=4)


def plain(page):
    return " ".join(re.sub(r"<[^>]+>", " ", page).replace("&#39;", "'").split())


def offered(session, name):
    return [shift for shift, *_ in open_shifts(session, staff(session, name), NOW)]


def make_oven(session, *names):
    for name in names:
        staff(session, name).also_jobs = ["oven"]
    session.flush()


@pytest.fixture
def opening(quiet):
    """An open oven shift on Friday, 2 to 10 PM with a 45 minute break: 7.25 hours."""
    return add_shift(quiet, None, FRIDAY, "14:00", "22:00", rest=45)


def test_only_shifts_for_your_jobs(quiet, opening):
    assert offered(quiet, "Sam") == offered(quiet, "Dee") == [opening]  # Sam also works oven
    assert offered(quiet, "Jo") == []
    with pytest.raises(Problem, match="a job you don't work"):
        ask_pickup(quiet, staff(quiet, "Jo"), opening, NOW)


def test_only_published_coming_open_shifts(quiet, opening):
    started = add_shift(quiet, None, TODAY, "08:00", "14:00")
    taken = add_shift(quiet, "Dee", FRIDAY + timedelta(days=1), "14:00", "20:00")
    draft = add_shift(quiet, None, FRIDAY + timedelta(days=7), "14:00", "20:00", publish=False)
    assert offered(quiet, "Sam") == [opening]
    for shift in (started, taken, draft):
        with pytest.raises(Problem, match="isn't open"):
            ask_pickup(quiet, staff(quiet, "Sam"), shift, NOW)


def test_only_when_available(quiet, opening):
    sam = staff(quiet, "Sam")
    set_availability(quiet, sam, {4: (clock_time("08:00"), clock_time("21:00"))})  # an hour short
    assert offered(quiet, "Sam") == []
    with pytest.raises(Problem, match="isn't available"):
        ask_pickup(quiet, sam, opening, NOW)
    set_availability(quiet, sam, {4: ALL_DAY})
    assert offered(quiet, "Sam") == [opening]


def test_not_on_time_off_or_while_already_working(quiet, opening):
    make_oven(quiet, "Jo")
    decide(quiet, ask_time_off(quiet, staff(quiet, "Jo"), FRIDAY, FRIDAY, "", TODAY), True, None, NOW)
    add_shift(quiet, "Sam", FRIDAY, "13:00", "15:00")
    for name, reason in (("Jo", "time off"), ("Sam", "already works")):
        assert offered(quiet, name) == []
        with pytest.raises(Problem, match=reason):
            ask_pickup(quiet, staff(quiet, name), opening, NOW)


def test_40_hours_is_allowed_and_more_is_blocked(quiet, opening):
    make_oven(quiet, "Jo")
    for name in ("Sam", "Jo"):
        for day in range(4):
            add_shift(quiet, name, NEXT_MONDAY + timedelta(days=day), "08:00", "16:00")
    add_shift(quiet, "Sam", FRIDAY + timedelta(days=1), "08:00", "08:45")  # 32.75 + 7.25 = 40
    add_shift(quiet, "Jo", FRIDAY + timedelta(days=1), "08:00", "09:15")   # 40.5
    assert [minutes for _, minutes, _ in open_shifts(quiet, staff(quiet, "Sam"), NOW)] == [2400]
    assert ask_pickup(quiet, staff(quiet, "Sam"), opening, NOW).status == "pending"
    assert offered(quiet, "Jo") == []
    with pytest.raises(Problem, match="40.5 hours that week, over 40"):
        ask_pickup(quiet, staff(quiet, "Jo"), opening, NOW)


def test_minors_limits_block(quiet, opening):
    make_oven(quiet, "Priya")
    priya = staff(quiet, "Priya")
    assert offered(quiet, "Priya") == [opening]  # 7.25 hours on a Friday is fine at 17
    tuesday = add_shift(quiet, None, NEXT_MONDAY + timedelta(days=1), "16:00", "20:30")  # 4.5 hours: 4 on school days
    with pytest.raises(Problem, match="under 18.*minors can work 4"):
        ask_pickup(quiet, priya, tuesday, NOW)
    for day in (0, 1, 2):  # 12 hours
        add_shift(quiet, "Priya", NEXT_MONDAY + timedelta(days=day), "17:00", "21:00")
    for day in (5, 6):  # and 14 more: Friday makes 33.25
        add_shift(quiet, "Priya", NEXT_MONDAY + timedelta(days=day), "12:00", "19:00")
    assert offered(quiet, "Priya") == []
    with pytest.raises(Problem, match="33.25 hours this week, minors can work 28"):
        ask_pickup(quiet, priya, opening, NOW)


def test_approving_checks_again(quiet, opening):
    sam = staff(quiet, "Sam")
    ask = ask_pickup(quiet, sam, opening, NOW)
    for day in range(4):
        add_shift(quiet, "Sam", NEXT_MONDAY + timedelta(days=day), "08:00", "17:00")
    with pytest.raises(Problem, match="43.25 hours"):
        decide(quiet, ask, True, None, NOW)
    assert (ask.status, opening.staff_profile_id) == ("pending", None)
    with pytest.raises(Problem, match="isn't open"):
        decide(quiet, ask, True, None, datetime(2027, 1, 1, 20, 0))  # it started
    decide(quiet, ask, False, None, NOW)
    assert ask.status == "denied"


def test_approving_fills_the_shift_and_closes_everything_else(quiet):
    make_oven(quiet, "Jo")
    shift = add_shift(quiet, "Dee", FRIDAY, "14:00", "22:00", rest=45)
    call = call_in_sick(quiet, staff(quiet, "Dee"), shift, "Private", NOW)
    with pytest.raises(Problem, match="called in sick"):
        ask_pickup(quiet, staff(quiet, "Dee"), shift, NOW)
    sams, jos = (ask_pickup(quiet, staff(quiet, name), shift, NOW) for name in ("Sam", "Jo"))
    decide(quiet, sams, True, staff(quiet, "Maria").user_id, NOW)
    assert shift.staff_profile_id == staff(quiet, "Sam").id
    assert (sams.status, jos.status, call.status) == ("approved", "denied", "approved")
    assert sams.decided_by_id == staff(quiet, "Maria").user_id
    assert messages(quiet, "Sam") == ["New shift: Fri, Jan 1, 2 PM – 10 PM (Oven)."]
    assert messages(quiet, "Jo") == ["Your request for Fri, Jan 1, 2 PM – 10 PM (Oven) was closed because "
                                     "someone else has it now."]
    with pytest.raises(Problem, match="already answered"):
        decide(quiet, jos, True, None, NOW)


def test_denying_leaves_it_open(quiet, opening):
    ask = ask_pickup(quiet, staff(quiet, "Sam"), opening, NOW)
    decide(quiet, ask, False, None, NOW)
    assert opening.staff_profile_id is None and offered(quiet, "Dee") == [opening]
    assert messages(quiet, "Sam") == ["Open shift, Fri, Jan 1, 2 PM – 10 PM (Oven): denied."]


def test_asking_twice(quiet, opening):
    sam = staff(quiet, "Sam")
    ask_pickup(quiet, sam, opening, NOW)
    with pytest.raises(Problem, match="already asked"):
        ask_pickup(quiet, sam, opening, NOW)
    assert [asked for *_, asked in open_shifts(quiet, sam, NOW)] == [True]


def test_giving_the_shift_by_hand_settles_requests(quiet, opening):
    asks = [ask_pickup(quiet, staff(quiet, name), opening, NOW) for name in ("Sam", "Dee")]
    cover(quiet, opening, staff(quiet, "Sam"), None, NOW)
    assert [ask.status for ask in asks] == ["approved", "denied"]


def test_changing_or_deleting_the_shift_closes_requests(quiet, opening):
    first = ask_pickup(quiet, staff(quiet, "Sam"), opening, NOW)
    save_shift(quiet, opening, None, "oven", FRIDAY, clock_time("15:00"), clock_time("22:00"), 45, None, NOW)
    second = ask_pickup(quiet, staff(quiet, "Sam"), opening, NOW)
    delete_shift(quiet, opening)
    assert (first.status, second.status) == ("denied", "denied")
    assert all(text.endswith("closed because the shift changed.") for text in messages(quiet, "Sam"))
    assert quiet.scalars(select(Shift)).all() == []


def test_from_dees_phone_to_sam_to_maria(quiet, app, log_in, nine_am):
    shift = add_shift(quiet, "Dee", FRIDAY, "14:00", "22:00", rest=45)
    add_shift(quiet, "Sam", FRIDAY, "08:00", "14:00")
    set_password(quiet, quiet.get(User, staff(quiet, "Dee").user_id), PASSWORD)
    quiet.commit()
    dee, sam, maria = log_in("dee@pizzo.example"), log_in(STAFF), log_in(MANAGER)
    assert "No open shifts" in plain(sam.get("/my-shifts").text)
    assert sam.post(f"/my-shifts/{shift.id}/pick-up").status_code == 400  # Dee still has it
    dee.post("/my-requests/sick", data={"shift_id": shift.id, "details": "Private reason"})

    page = plain(sam.get("/my-shifts").text)
    assert "2 PM – 10 PM Oven · 13.25 hours that week with this shift Ask for this shift" in page
    assert "Dee" not in page and "sick" not in page and "Private" not in page
    assert sam.post(f"/my-shifts/{shift.id}/pick-up").status_code == 302
    assert "Waiting for your manager" in sam.get("/my-shifts").text
    assert sam.post(f"/my-shifts/{shift.id}/pick-up").status_code == 400  # a double tap
    ask = quiet.scalar(select(Request.id).where(Request.kind == "pickup"))
    assert sam.post(f"/requests/{ask}", data={"answer": "approve"}).status_code == 403

    page = plain(maria.get("/requests").text)
    assert "Sam Rivera · Open shift, Fri, Jan 1, 2 PM – 10 PM (Oven)" in page
    assert "13.25 hours that week with this shift. ! Spread of hours" in page
    assert maria.post(f"/requests/{ask}", data={"answer": "approve"}).status_code == 302
    assert "Nothing is waiting." in maria.get("/requests").text  # the sick call is settled too
    page = plain(sam.get("/my-shifts").text)
    assert "2 PM – 10 PM" in page and "No open shifts" in page
    assert "New shift: Fri, Jan 1, 2 PM" in sam.get("/notifications").text


def test_the_manager_sees_why_a_request_cannot_be_approved(quiet, log_in, nine_am, opening):
    ask = ask_pickup(quiet, staff(quiet, "Sam"), opening, NOW)
    add_shift(quiet, "Sam", FRIDAY, "12:00", "15:00")
    quiet.commit()
    maria = log_in(MANAGER)
    assert "Can't be approved Sam Rivera already works" in plain(maria.get("/requests").text)
    assert maria.post(f"/requests/{ask.id}", data={"answer": "approve"}).status_code == 400
    assert maria.post(f"/requests/{ask.id}", data={"answer": "deny"}).status_code == 302
