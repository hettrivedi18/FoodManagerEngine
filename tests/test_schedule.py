"""The weekly grid, publishing, and what happens when shifts change."""
import re
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from conftest import MANAGER, NEXT_MONDAY, STAFF, TODAY, add_shift, clock_time, messages, staff
from fme.models import AuditLog, Request, Schedule, Shift
from fme.ny_rules import block
from fme.requests import ask_swap, ask_time_off, decide
from fme.schedule import covers, delete_shift, publish, save_shift, send_home, week_view
from fme.shop import Problem

NOW = datetime(2026, 12, 23, 14, 0)
FRIDAY = NEXT_MONDAY + timedelta(days=4)


def plain(page):
    return " ".join(re.sub(r"<[^>]+>", " ", page).replace("&#39;", "'").split())


def row(view, name):
    return next((row for row in view.rows if row.profile.user.name.startswith(name)), None)


def move(session, shift, name, starts="14:00", ends="22:00", day=FRIDAY):
    return save_shift(session, shift, staff(session, name) if name else None, shift.job, day, clock_time(starts),
                      clock_time(ends), 45, None, NOW)


def test_the_grid_has_everyone_and_their_hours(quiet):
    add_shift(quiet, "Maria", FRIDAY, "10:00", "17:00", rest=30)
    add_shift(quiet, "Ana", FRIDAY, "17:00", "22:00")
    add_shift(quiet, "Ana", FRIDAY + timedelta(days=1), "17:00", "22:00")
    add_shift(quiet, None, FRIDAY, "17:00", "22:00", job="driver")
    view = week_view(quiet, NEXT_MONDAY)
    assert len(view.rows) == 7
    assert (row(view, "Maria").minutes, row(view, "Ana").minutes, row(view, "Dee").minutes) == (390, 600, 0)
    assert len(row(view, "Ana").days[FRIDAY]) == 1 and len(view.open[FRIDAY]) == 1


def test_the_dishwasher_filter(quiet):
    add_shift(quiet, "Ana", FRIDAY, "17:00", "22:00")
    add_shift(quiet, "Sam", FRIDAY, "08:00", "14:00")
    add_shift(quiet, "Sam", FRIDAY, "15:00", "18:00", job="dishwasher")
    add_shift(quiet, None, FRIDAY, "17:00", "22:00", job="driver")
    view = week_view(quiet, NEXT_MONDAY, "dishwasher")
    assert [r.profile.user.name for r in view.rows] == ["Ana Lopez", "Sam Rivera"]
    assert len(row(view, "Sam").days[FRIDAY]) == 1 and row(view, "Sam").minutes == 540  # all their hours
    assert not view.open


def test_the_seeded_page(log_in, nine_am):
    maria = log_in(MANAGER)
    page = plain(maria.get("/schedule").text)
    assert "✓ Published" in page and "Maria Russo Pizza maker · Manager" in page and "Needs cover" in page
    page = plain(maria.get(f"/schedule?week={FRIDAY}").text)
    assert "Draft: staff can't see it" in page and "Overtime 42 hours, 2 at 1.5 times pay" in page
    assert "Spread of hours Fri: over 10 hours" in page
    page = plain(maria.get(f"/schedule?week={FRIDAY}&job=dishwasher").text)
    assert "Ana Lopez" in page and "Dee Carter" not in page
    for odd in ("week=nonsense", "week=0001-01-01", "job=boss", "day=x"):
        assert maria.get(f"/schedule?{odd}").status_code == 200, odd


def test_drafts_are_hidden_until_published(quiet, log_in, nine_am):
    add_shift(quiet, "Sam", NEXT_MONDAY, "08:00", "14:00", publish=False)
    quiet.commit()
    maria, sam = log_in(MANAGER), log_in(STAFF)
    for path in ("/my-shifts", f"/my-hours?week={NEXT_MONDAY}", "/my-requests"):
        assert "Dec 28, 8 AM" not in sam.get(path).text and "8 AM – 2 PM" not in sam.get(path).text, path
    assert messages(quiet, "Sam") == []

    assert maria.post("/schedule/publish", data={"week": NEXT_MONDAY}).status_code == 302
    assert "8 AM – 2 PM" in sam.get("/my-shifts").text
    quiet.expire_all()
    assert messages(quiet, "Sam") == ["The schedule for the week of Dec 28 is out."]
    assert messages(quiet, "Dee") == []
    assert quiet.scalar(select(AuditLog.details).where(AuditLog.action == "schedule_published")) == {
        "week_start": "2026-12-28", "warnings": 0}
    assert maria.post("/schedule/publish", data={"week": NEXT_MONDAY}).status_code == 400


def test_an_empty_week_cannot_be_published(quiet):
    with pytest.raises(Problem, match="Add a shift"):
        publish(quiet, NEXT_MONDAY, None, NOW)


def test_warnings_do_not_block_publishing(quiet):
    for day in range(6):
        add_shift(quiet, "Dee", NEXT_MONDAY + timedelta(days=day), "14:00", "22:00", publish=False)
    publish(quiet, NEXT_MONDAY, None, NOW)
    assert week_view(quiet, NEXT_MONDAY).published
    assert quiet.scalar(select(AuditLog.details))["warnings"] == 7  # overtime and six missing meal breaks


def test_overlapping_shifts_are_refused(quiet):
    add_shift(quiet, "Dee", FRIDAY, "14:00", "22:00")
    with pytest.raises(Problem, match="Dee Carter already works Fri, Jan 1, 2 PM – 10 PM"):
        add_shift(quiet, "Dee", FRIDAY, "21:00", "23:00")
    quiet.rollback()


def test_back_to_back_shifts_are_fine(quiet):
    add_shift(quiet, "Dee", FRIDAY, "10:00", "14:00")
    assert add_shift(quiet, "Dee", FRIDAY, "14:00", "18:00").id


def test_impossible_shifts(quiet):
    for starts, ends, rest in [("08:00", "08:00", 0), ("08:00", "07:00", 0), ("08:00", "10:00", 120)]:
        with pytest.raises(Problem):
            add_shift(quiet, "Dee", FRIDAY, starts, ends, rest)
        quiet.rollback()


def test_past_midnight_and_the_night_the_clocks_change(quiet):
    late = add_shift(quiet, "Dee", FRIDAY, "17:00", "01:00")
    assert block(quiet, late).length == 480 and block(quiet, late).end.day == 2
    # Clocks go back at 2 AM on Nov 1, 2026 and forward on Mar 14, 2027.
    assert block(quiet, add_shift(quiet, "Dee", date(2026, 10, 31), "22:00", "04:00")).length == 420
    assert block(quiet, add_shift(quiet, "Dee", date(2027, 3, 13), "22:00", "04:00")).length == 300


def test_changes_to_a_published_week_reach_the_people_affected(quiet):
    shift = add_shift(quiet, "Dee", FRIDAY, "14:00", "22:00", rest=45)
    move(quiet, shift, "Dee")  # nothing changed
    assert messages(quiet, "Dee") == []
    move(quiet, shift, "Dee", starts="15:00")
    move(quiet, shift, "Jo", starts="15:00")
    delete_shift(quiet, shift)
    late = "Fri, Jan 1, 3 PM – 10 PM (Oven)"
    assert messages(quiet, "Dee") == [f"Your shift changed: Fri, Jan 1, 2 PM – 10 PM (Oven) is now {late}.",
                                      f"You're no longer working {late}."]
    assert messages(quiet, "Jo") == [f"New shift: {late}.", f"You're no longer working {late}."]


def test_changing_or_deleting_a_shift_closes_its_swaps(quiet):
    shift = add_shift(quiet, "Dee", FRIDAY, "14:00", "22:00")
    swap = ask_swap(quiet, staff(quiet, "Dee"), shift, staff(quiet, "Jo"), "", NOW)
    move(quiet, shift, "Dee", starts="15:00")
    assert swap.status == "denied"
    again = ask_swap(quiet, staff(quiet, "Dee"), shift, staff(quiet, "Jo"), "", NOW)
    delete_shift(quiet, shift)
    assert (again.status, again.shift_id) == ("denied", None)
    assert quiet.scalars(select(Shift)).all() == []


def test_time_off_shows_on_the_grid(quiet):
    add_shift(quiet, "Dee", FRIDAY, "14:00", "20:00")
    ask = ask_time_off(quiet, staff(quiet, "Dee"), FRIDAY, FRIDAY, "", TODAY)
    decide(quiet, ask, True, None, NOW)
    assert [w.rule for w in row(week_view(quiet, NEXT_MONDAY), "Dee").warnings] == ["Time off"]


def test_sent_home_early(quiet):
    yesterday = TODAY - timedelta(days=1)
    shift = add_shift(quiet, "Priya", yesterday, "17:00", "21:00")
    for bad in ("16:00", "17:00", "21:00"):
        with pytest.raises(Problem):
            send_home(quiet, shift, clock_time(bad), 0, NOW)
    send_home(quiet, shift, clock_time("18:00"), 0, NOW)
    assert block(quiet, shift).minutes == 60
    found = row(week_view(quiet, yesterday - timedelta(days=1)), "Priya").warnings
    assert [w.text for w in found] == ["Tue: sent home early, so 2 more hours at minimum wage"]


def test_the_shift_form(quiet, log_in, nine_am):
    maria, dee = log_in(MANAGER), staff(quiet, "Dee")
    assert maria.get(f"/schedule/shifts/new?day={FRIDAY}&staff={dee.id}").status_code == 200
    form = {"staff_profile_id": dee.id, "job": "oven", "day": FRIDAY, "starts": "14:00", "ends": "22:00",
            "break_minutes": "45"}
    assert maria.post("/schedule/shifts/new", data=form).status_code == 302
    for bad in ({"starts": ""}, {"day": "x"}, {"break_minutes": "lots"}, {"staff_profile_id": "999"}, {"job": ""}):
        assert maria.post("/schedule/shifts/new", data={**form, "starts": "08:00", "ends": "09:00", **bad}
                          ).status_code == 400, bad
    shift = quiet.scalars(select(Shift)).one()
    assert (shift.starts_at, shift.break_minutes) == (datetime(2027, 1, 1, 19, 0), 45)
    assert "2 PM – 10 PM" in maria.get(f"/schedule?week={FRIDAY}").text
    assert maria.get(f"/schedule/shifts/{shift.id}").status_code == 200
    maria.post(f"/schedule/shifts/{shift.id}", data={**form, "staff_profile_id": ""})
    quiet.expire_all()
    assert shift.staff_profile_id is None and covers(quiet, shift)
    assert maria.post(f"/schedule/shifts/{shift.id}/delete").status_code == 302
    quiet.expire_all()
    assert quiet.scalars(select(Shift)).all() == []


def test_no_school_changes_the_limits_for_minors(quiet, log_in, nine_am):
    add_shift(quiet, "Priya", NEXT_MONDAY, "14:00", "20:00")
    quiet.commit()
    maria = log_in(MANAGER)
    assert "minors can work 4" in maria.get(f"/schedule?week={NEXT_MONDAY}").text
    maria.post("/schedule/school", data={"week": NEXT_MONDAY, "school_out": "on"})
    assert "minors can work" not in maria.get(f"/schedule?week={NEXT_MONDAY}").text.replace("minors can work more", "")
    quiet.expire_all()
    assert quiet.scalars(select(Schedule.school_out)).all() == [True]
    assert quiet.scalars(select(Request)).all() == []
