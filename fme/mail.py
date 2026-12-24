"""All email goes through send_mail().

MAIL_BACKEND=outbox  saves the email to the outbox table and prints it (development only)
MAIL_BACKEND=smtp    sends it through the server in the SMTP_* settings

The public demo sets it to "off": nothing is sent, saved or printed.
"""
import logging
import smtplib
import ssl
import threading
from email.message import EmailMessage

from fme.models import Outbox

BACKENDS = ("outbox", "smtp")
log = logging.getLogger(__name__)


def send_mail(session, config, to, subject, body):
    """Commit first: an SMTP email can arrive before the session's changes are saved."""
    if config["MAIL_BACKEND"] == "off":
        return
    if config["MAIL_BACKEND"] == "smtp":
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = config["SMTP_FROM"], to, subject
        message.set_content(body)
        # In the background, so response time doesn't reveal that an email was sent.
        threading.Thread(target=_send_smtp, args=(dict(config), message)).start()
    else:
        session.add(Outbox(to_email=to, subject=subject, body=body))
        session.commit()
        print(f"\n--- Email to {to}: {subject}\n{body}\n---", flush=True)


def _send_smtp(config, message):
    try:
        with smtplib.SMTP(config["SMTP_HOST"], config["SMTP_PORT"], timeout=15) as server:
            server.starttls(context=ssl.create_default_context())
            if config["SMTP_USER"]:
                server.login(config["SMTP_USER"], config["SMTP_PASSWORD"])
            server.send_message(message)
    except Exception:
        log.exception("Could not send an email")
