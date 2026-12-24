"""Profiles, wages and deactivating people."""
from datetime import datetime, timedelta

from sqlalchemy import select

from conftest import MANAGER, NEXT_MONDAY, PASSWORD, STAFF, TODAY, add_shift, messages, staff, try_login, user
from fme.models import AuditLog, Request, StaffProfile
from fme.requests import ask_swap, ask_time_off


NOW = datetime(2026, 12, 23, 14, 0)


def edit(client, user_id, **data):
    return client.post(f"/staff/{user_id}", data={"job": "oven", "wage": "18.00", **data})


def test_edit_a_profile_and_audit_the_wage(quiet, log_in):
    maria, sam = log_in(MANAGER), staff(quiet, "Sam")
    assert edit(maria, sam.user_id, wage="$19.50", minor="on").status_code == 302
    assert edit(maria, sam.user_id, wage="19.50").status_code == 302  # same wage: no new audit row
    quiet.expire_all()
    assert (sam.job, sam.hourly_wage_cents, sam.minor) == ("oven", 1950, False)
    rows = quiet.scalars(select(AuditLog).where(AuditLog.action == "wage_changed")).all()
    assert [row.details for row in rows] == [{"for_user_id": sam.user_id, "old_cents": 1900, "new_cents": 1950}]


def test_also_works_jobs(quiet, log_in):
    maria, sam = log_in(MANAGER), staff(quiet, "Sam")
    assert "Dough, also Oven" in maria.get("/staff").text
    assert edit(maria, sam.user_id, job="dough_maker", also_jobs=["dough_maker", "driver", "cashier"]).status_code == 302
    quiet.expire_all()
    assert sam.jobs == ["dough_maker", "cashier", "driver"]  # never the main job twice
    assert edit(maria, sam.user_id, also_jobs=["boss"]).status_code == 400
    assert edit(maria, sam.user_id, job="dough_maker").status_code == 302  # nothing ticked
    quiet.expire_all()
    assert sam.also_jobs == []


def test_low_wages_warn_and_bad_ones_are_refused(quiet, log_in):
    maria, sam = log_in(MANAGER), staff(quiet, "Sam")
    reply = maria.post(f"/staff/{sam.user_id}", data={"job": "oven", "wage": "15.99"}, follow_redirects=True)
    assert "under the $16.00 minimum" in reply.text
    for bad in ({"wage": ""}, {"wage": "0"}, {"wage": "-5"}, {"job": "boss"}):
        assert edit(maria, sam.user_id, **bad).status_code == 400, bad
    manager = staff(quiet, "Maria")
    assert edit(maria, manager.user_id, wage="").status_code == 302  # salaried


def test_an_invited_person_needs_a_job_first(quiet, engine, log_in):
    maria = log_in(MANAGER)
    maria.post("/staff/invite", data={"name": "New Person", "email": "new@pizzo.example"})
    new = user(engine, "new@pizzo.example")
    assert "Needs a job and wage" in maria.get("/staff").text
    assert "New Person" not in maria.get("/schedule").text
    edit(maria, new.id)
    assert quiet.scalar(select(StaffProfile).where(StaffProfile.user_id == new.id)).hired_on is not None
    assert "New Person" in maria.get("/schedule").text


def test_deactivating_ends_access_and_opens_shifts(quiet, app, client, engine, log_in, nine_am):
    past = add_shift(quiet, "Sam", TODAY - timedelta(days=1), "08:00", "14:00")
    coming = add_shift(quiet, "Sam", NEXT_MONDAY, "08:00", "14:00")
    dees = add_shift(quiet, "Dee", NEXT_MONDAY, "15:00", "20:00")
    ask_time_off(quiet, staff(quiet, "Sam"), NEXT_MONDAY, NEXT_MONDAY, "", TODAY)
    ask_swap(quiet, staff(quiet, "Dee"), dees, staff(quiet, "Sam"), "", NOW)
    quiet.commit()
    maria, sam, sam_id = log_in(MANAGER), log_in(STAFF), staff(quiet, "Sam").user_id

    assert maria.post(f"/staff/{sam_id}/deactivate").status_code == 302
    assert sam.get("/my-shifts").location == "/login"
    assert try_login(client, STAFF).status_code == 401
    quiet.expire_all()
    assert past.staff_profile_id == staff(quiet, "Sam").id and coming.staff_profile_id is None
    assert set(quiet.scalars(select(Request.status))) == {"denied"}
    assert "Sam Rivera can't take the shift" in messages(quiet, "Dee")[-1]
    assert quiet.scalar(select(AuditLog.details).where(AuditLog.action == "staff_deactivated")) == {
        "for_user_id": sam_id, "shifts_opened": 1}

    assert maria.post(f"/staff/{sam_id}/deactivate").status_code == 400
    assert maria.post(f"/staff/{sam_id}/reactivate").status_code == 302
    assert log_in(STAFF, PASSWORD).get("/my-shifts").status_code == 200


def test_managers_cannot_be_deactivated(quiet, log_in):
    maria = log_in(MANAGER)
    assert maria.post(f"/staff/{staff(quiet, 'Maria').user_id}/deactivate").status_code == 400
    assert maria.get("/today").status_code == 200
