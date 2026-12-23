import re

import pytest
from sqlalchemy import select

from conftest import MANAGER, PASSWORD, STAFF, link_in, try_login, user
from fme.db import admin_session, shop_session
from fme.models import AccountToken, Outbox, User
from fme.security import find_token, use_token

NEW = "a brand new password"
REPLY = "If that email has an account, we sent a reset link."


def ask(client, email, **kwargs):
    return client.post("/forgot-password", data={"email": email}, **kwargs)


def emails(engine):
    with admin_session(engine) as session:
        return session.scalars(select(Outbox).order_by(Outbox.id)).all()


def choose(client, link, password=NEW, confirm=None):
    return client.post(link, data={"password": password, "confirm": confirm or password})


@pytest.fixture
def link(app, engine):
    """A reset link for Maria."""
    ask(app.test_client(), MANAGER)
    return link_in(emails(engine)[-1].body, "reset")


def test_same_response_for_every_email(app, engine, pizzo):
    with shop_session(engine, pizzo) as session:
        session.scalar(select(User).where(User.email == STAFF)).active = False
        session.commit()
    replies = []
    for email in (MANAGER, "nobody@x.example", STAFF, "jo@pizzo.example"):  # known, unknown, inactive, invited
        client = app.test_client()
        reply = ask(client, email)
        page = re.sub(r'value="[^"]+"', "", client.get("/login").text)  # the CSRF token always differs
        replies.append((reply.status_code, reply.location, reply.data, page))
    assert len(set(replies)) == 1
    assert REPLY in replies[0][3]
    assert [e.to_email for e in emails(engine)] == [MANAGER]


def test_link_works_once(client, link, engine):
    assert client.get(link).status_code == 200
    assert client.get(link).status_code == 200  # opening it doesn't use it up
    assert choose(client, link).location == "/login"
    assert try_login(client, MANAGER, PASSWORD).status_code == 401
    assert try_login(client, MANAGER, NEW).status_code == 302
    assert client.get(link).status_code == 400
    assert choose(client, link, "yet another password").status_code == 400


def test_two_submissions_at_once_only_work_once(app, engine, pizzo, link):
    token = link.rsplit("/", 1)[1]
    first, second = find_token(engine, token, "reset"), find_token(engine, token, "reset")
    for found, expected in [(first, True), (second, False)]:
        with shop_session(engine, pizzo) as session:
            assert use_token(session, found, NEW) is expected
            session.commit()


def test_link_expires_after_an_hour(client, link, clock):
    clock(59 * 60)
    assert client.get(link).status_code == 200
    clock(2 * 60)
    assert client.get(link).status_code == 400
    assert choose(client, link).status_code == 400


def test_tampered_and_wrong_kind_of_link(client, link):
    changed = link[:-1] + ("A" if link[-1] != "A" else "B")
    for bad in (changed, link.replace("/reset/", "/invite/")):
        assert client.get(bad).status_code == 400
        assert choose(client, bad).status_code == 400
    assert try_login(client, MANAGER).status_code == 302  # unchanged


def test_bad_passwords_keep_the_link(client, link):
    assert choose(client, link, "short").status_code == 400
    assert choose(client, link, "x" * 201).status_code == 400
    assert choose(client, link, NEW, confirm="something different").status_code == 400
    assert choose(client, link).status_code == 302


def test_only_a_hash_is_stored(link, engine):
    with admin_session(engine) as session:
        stored = session.scalar(select(AccountToken.token_hash))
    assert len(stored) == 64 and stored not in link


@pytest.mark.parametrize("email", [MANAGER, "nobody@x.example"])
def test_3_requests_per_email_per_hour(client, engine, clock, email):
    for n in range(3):
        assert ask(client, email, environ_base={"REMOTE_ADDR": f"10.0.0.{n}"}).status_code == 302
    assert ask(client, email).status_code == 429
    assert len(emails(engine)) == (3 if email == MANAGER else 0)
    clock(3601)
    assert ask(client, email).status_code == 302


def test_5_requests_per_address_per_minute(client):
    for n in range(5):
        assert ask(client, f"{n}@x.example").status_code == 302
    assert ask(client, MANAGER).status_code == 429


def test_reset_ends_all_sessions_and_other_links(app, client, engine, link, log_in):
    phone, laptop = log_in(MANAGER), log_in(MANAGER)
    ask(client, MANAGER)
    other_link = link_in(emails(engine)[-1].body, "reset")
    choose(client, link)
    assert phone.get("/today").location == laptop.get("/today").location == "/login"
    assert client.get(other_link).status_code == 400


def test_links_ignore_a_faked_host(client, engine):
    ask(client, MANAGER, headers={"Host": "evil.example"})
    assert "https://shop.example/reset/" in emails(engine)[0].body
    assert "evil" not in emails(engine)[0].body


def test_manager_makes_a_reset_link_for_staff(client, engine, log_in):
    page = log_in(MANAGER).post(f"/staff/{user(engine, STAFF).id}/link")
    assert choose(client, link_in(page.text, "reset")).status_code == 302
    assert try_login(client, STAFF, NEW).status_code == 302


def test_manager_cannot_reset_managers_or_other_shops(engine, log_in, other_shop):
    _, other_manager, other_staff = other_shop
    maria = log_in(MANAGER)
    for user_id in (user(engine, MANAGER).id, other_manager, other_staff, 9999):
        assert maria.post(f"/staff/{user_id}/link").status_code == 404
    with admin_session(engine) as session:
        assert session.scalars(select(AccountToken)).all() == []


def test_a_token_cannot_be_used_from_another_shop(engine, other_shop, pizzo, link):
    found = find_token(engine, link.rsplit("/", 1)[1], "reset")
    with shop_session(engine, other_shop[0]) as session:
        assert use_token(session, found, NEW) is False
