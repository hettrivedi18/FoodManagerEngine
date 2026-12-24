import smtplib
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from conftest import MANAGER
from fme import mail
from fme.db import admin_session
from fme.models import Outbox
from fme.web import create_app


def test_outbox_saves_and_prints(client, engine, capsys):
    client.post("/forgot-password", data={"email": MANAGER})
    with admin_session(engine) as session:
        body = session.scalar(select(Outbox.body))
    assert "https://shop.example/reset/" in body
    assert body in capsys.readouterr().out


class FakeSMTP:
    calls = []

    def __init__(self, host, port, timeout):
        self.calls.append(("connect", host, port))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def starttls(self, context):
        self.calls.append(("starttls",))

    def login(self, *credentials):
        self.calls.append(("login", *credentials))

    def send_message(self, message):
        self.calls.append(("send", message["From"], message["To"], message.get_content()))


class NowThread:
    """Runs the work straight away instead of in the background."""

    def __init__(self, target, args):
        self.start = lambda: target(*args)


@pytest.fixture
def smtp(app, monkeypatch):
    # Only for mail.py: the rate limiter needs real threads for its timer.
    monkeypatch.setattr(mail, "threading", SimpleNamespace(Thread=NowThread))
    app.config.update(MAIL_BACKEND="smtp", SMTP_HOST="mail.example", SMTP_PORT=587,
                      SMTP_USER="u", SMTP_PASSWORD="p", SMTP_FROM="shop@pizzo.example")


def test_smtp_sends_over_tls_and_saves_nothing(client, engine, smtp, monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(FakeSMTP, "calls", [])
    client.post("/forgot-password", data={"email": MANAGER})
    connect, starttls, login, send = FakeSMTP.calls
    assert (connect, starttls, login) == (("connect", "mail.example", 587), ("starttls",), ("login", "u", "p"))
    assert send[1:3] == ("shop@pizzo.example", MANAGER) and "/reset/" in send[3]
    with admin_session(engine) as session:
        assert session.scalars(select(Outbox)).all() == []


def test_a_mail_failure_does_not_show(client, smtp, monkeypatch, caplog):
    def broken(*_args, **_kwargs):
        raise OSError("mail server is down")
    monkeypatch.setattr(smtplib, "SMTP", broken)
    assert client.post("/forgot-password", data={"email": MANAGER}).status_code == 302
    assert "Could not send an email" in caplog.text


@pytest.mark.parametrize("backend, complaint", [(None, "MAIL_BACKEND"), ("pigeon", "MAIL_BACKEND"), ("smtp", "SMTP_HOST")])
def test_bad_mail_settings_stop_the_app(monkeypatch, backend, complaint):
    monkeypatch.delenv("MAIL_BACKEND") if backend is None else monkeypatch.setenv("MAIL_BACKEND", backend)
    with pytest.raises(RuntimeError, match=complaint):
        create_app()
