import pytest

from conftest import MANAGER, PASSWORD, STAFF, link_in, try_login, user

EMAIL = "new@pizzo.example"


def invite(client, email=EMAIL, name="New Person"):
    return client.post("/staff/invite", data={"name": name, "email": email})


def choose(client, link, password=PASSWORD):
    return client.post(link, data={"password": password, "confirm": password})


@pytest.fixture
def link(app, log_in):
    return link_in(invite(log_in(MANAGER)).text, "invite")


def test_invite_and_join(client, engine, pizzo, link):
    assert try_login(client, EMAIL).status_code == 401
    assert choose(client, link).location == "/login"
    assert try_login(client, EMAIL).status_code == 302
    assert client.get("/my-shifts").status_code == 200
    joined = user(engine, EMAIL)
    assert (joined.role, joined.restaurant_id) == ("staff", pizzo)


def test_link_works_once(client, link):
    choose(client, link)
    assert choose(client, link, "someone else's password").status_code == 400


def test_link_expires_after_7_days(client, link, clock):
    clock(7 * 86400 - 60)
    assert client.get(link).status_code == 200
    clock(120)
    assert choose(client, link).status_code == 400


def test_an_expired_invite_can_be_replaced(client, engine, link, clock, log_in):
    clock(8 * 86400)
    page = log_in(MANAGER).post(f"/staff/{user(engine, EMAIL).id}/link").text
    assert choose(client, link_in(page, "invite")).status_code == 302


def test_tampered_link(client, link):
    assert choose(client, link + "x").status_code == 400
    assert client.get(link.replace("/invite/", "/reset/")).status_code == 400


def test_email_already_in_use(log_in, other_shop):
    maria = log_in(MANAGER)
    for email in (STAFF, STAFF.upper(), "staff@other.example"):
        reply = invite(maria, email)
        assert reply.status_code == 400 and "already has an account" in reply.text


def test_invalid_details(log_in):
    maria = log_in(MANAGER)
    assert invite(maria, "not an email").status_code == 400
    assert invite(maria, name=" ").status_code == 400


def test_role_and_shop_cannot_be_chosen(engine, pizzo, log_in, other_shop):
    log_in(MANAGER).post("/staff/invite", data={
        "name": "X", "email": EMAIL, "role": "manager", "restaurant_id": other_shop[0]})
    assert (user(engine, EMAIL).role, user(engine, EMAIL).restaurant_id) == ("staff", pizzo)


def test_staff_cannot_invite(engine, log_in):
    assert invite(log_in(STAFF)).status_code == 403
    assert user(engine, EMAIL) is None
