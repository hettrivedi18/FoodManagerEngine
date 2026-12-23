import json

from sqlalchemy import select

from conftest import MANAGER, PASSWORD, STAFF, link_in, try_login, user
from fme.db import admin_session
from fme.models import AuditLog, Outbox
from fme.set_password import set_manager_password

NEW = "a brand new password"


def test_each_action_writes_one_row_without_secrets(app, client, engine, pizzo, log_in):
    secrets = [PASSWORD, NEW, "wrong password"]
    maria_id, sam_id = user(engine, MANAGER).id, user(engine, STAFF).id
    try_login(client, MANAGER, "wrong password")
    try_login(client, "nobody@x.example", "wrong password")  # unknown: nothing to log it against
    maria = log_in(MANAGER)

    page = maria.post("/staff/invite", data={"name": "New", "email": "new@pizzo.example"}).text
    link = link_in(page, "invite")
    client.post(link, data={"password": NEW, "confirm": NEW})
    secrets.append(link.rsplit("/", 1)[1])
    new_id = user(engine, "new@pizzo.example").id

    secrets.append(link_in(maria.post(f"/staff/{sam_id}/link").text, "reset").rsplit("/", 1)[1])

    client.post("/forgot-password", data={"email": MANAGER})
    with admin_session(engine) as session:
        link = link_in(session.scalar(select(Outbox.body)), "reset")
    client.post(link, data={"password": NEW, "confirm": NEW})
    secrets.append(link.rsplit("/", 1)[1])

    set_manager_password(engine, MANAGER, NEW)

    with admin_session(engine) as session:
        rows = session.scalars(select(AuditLog).order_by(AuditLog.id)).all()
    assert [(r.action, r.user_id, r.details) for r in rows] == [
        ("login_failed", maria_id, None),
        ("login", maria_id, None),
        ("invite_link_created", maria_id, {"for_user_id": new_id}),
        ("invite_accepted", new_id, None),
        ("reset_link_created", maria_id, {"for_user_id": sam_id}),
        ("reset_requested", maria_id, None),
        ("password_reset", maria_id, None),
        ("password_set", maria_id, {"by": "terminal"}),
    ]
    assert {r.restaurant_id for r in rows} == {pizzo}
    everything = json.dumps([(r.action, r.details) for r in rows])
    assert not any(secret in everything for secret in secrets)
