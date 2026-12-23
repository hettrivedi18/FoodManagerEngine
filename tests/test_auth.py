import pytest
from sqlalchemy import select

from conftest import MANAGER, PASSWORD, STAFF, try_login, user
from fme.db import shop_session
from fme.models import User
from fme.seed import seed
from fme.set_password import set_manager_password
from fme.web import create_app


@pytest.mark.parametrize("email, page", [(MANAGER, "/today"), (STAFF, "/my-shifts"), (" MARIA@Pizzo.example ", "/today")])
def test_login_opens_the_right_page(client, email, page):
    assert try_login(client, email).status_code == 302
    assert client.get("/").location == page
    assert client.get(page).status_code == 200


def test_failed_logins_look_the_same(client, engine, pizzo):
    with shop_session(engine, pizzo) as session:
        session.scalar(select(User).where(User.email == STAFF)).active = False
        session.commit()
    replies = [
        try_login(client, MANAGER, "wrong password"),
        try_login(client, "nobody@pizzo.example"),
        try_login(client, STAFF),                # inactive
        try_login(client, "jo@pizzo.example"),   # has no password yet
    ]
    assert {r.status_code for r in replies} == {401}
    assert all("Wrong email or password." in r.text for r in replies)
    assert client.get("/today").location == "/login"


def test_passwords_are_stored_as_argon2(app, engine):
    stored = user(engine, MANAGER).password_hash
    assert stored.startswith("$argon2id$") and PASSWORD not in stored


def test_lockout_after_5_failures(app, client, clock):
    for _ in range(5):
        assert try_login(client, MANAGER, "wrong").status_code == 401
    assert try_login(client, MANAGER).status_code == 429  # even with the right password
    # The email is locked from any address.
    elsewhere = app.test_client().post(
        "/login", data={"email": MANAGER, "password": PASSWORD}, environ_base={"REMOTE_ADDR": "10.0.0.9"})
    assert elsewhere.status_code == 429
    clock(61)
    assert try_login(client, MANAGER).status_code == 302


def test_lockout_by_address_covers_many_emails(client):
    for n in range(5):
        assert try_login(client, f"guess{n}@x.example").status_code == 401
    assert try_login(client, MANAGER).status_code == 429


def test_successful_logins_are_not_counted(log_in):
    for _ in range(8):
        log_in(MANAGER)


def test_logout(log_in):
    client = log_in(MANAGER)
    assert client.post("/logout").location == "/login"
    assert client.get("/today").location == "/login"


def test_session_ends_after_8_hours_even_if_active(log_in, clock):
    client = log_in(MANAGER)
    clock(7.9 * 3600)
    assert client.get("/today").status_code == 200
    clock(0.2 * 3600)
    assert client.get("/today").location == "/login"


def test_deactivating_someone_ends_their_session(log_in, engine, pizzo):
    client = log_in(STAFF)
    with shop_session(engine, pizzo) as session:
        session.scalar(select(User).where(User.email == STAFF)).active = False
        session.commit()
    assert client.get("/my-shifts").location == "/login"


def test_resetting_the_demo_ends_sessions(log_in, engine):
    client = log_in(MANAGER)
    seed(engine, reset=True)
    set_manager_password(engine, MANAGER, PASSWORD)  # same id and password, new session key
    assert client.get("/today").location == "/login"


def test_cookie_flags(client):
    cookie = try_login(client, MANAGER).headers["Set-Cookie"]
    assert all(flag in cookie for flag in ("HttpOnly", "Secure", "SameSite=Lax", "Expires="))


def test_secure_cookies_can_be_turned_off_for_local_http(monkeypatch):
    monkeypatch.setenv("COOKIE_SECURE", "false")
    assert create_app().config["SESSION_COOKIE_SECURE"] is False


@pytest.mark.parametrize("key", [None, "", "short"])
def test_the_app_needs_a_secret_key(monkeypatch, key):
    monkeypatch.delenv("SECRET_KEY") if key is None else monkeypatch.setenv("SECRET_KEY", key)
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app()


def test_terminal_command_is_for_managers(app, engine, log_in):
    old_session = log_in(MANAGER)
    set_manager_password(engine, MANAGER, "a brand new password")
    assert old_session.get("/today").location == "/login"
    log_in(MANAGER, "a brand new password")
    for email in (STAFF, "nobody@pizzo.example"):
        with pytest.raises(ValueError, match="No manager"):
            set_manager_password(engine, email, "a brand new password")
    with pytest.raises(ValueError, match="at least 12"):
        set_manager_password(engine, MANAGER, "short")
