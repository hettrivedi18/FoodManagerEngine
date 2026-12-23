"""Passwords, one-time links and the audit log."""
import hashlib
import secrets
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import select, update

from fme.db import admin_session
from fme.models import AccountToken, AuditLog, User, utcnow

MIN_PASSWORD, MAX_PASSWORD = 12, 200
LINK_LIFETIME = {"invite": timedelta(days=7), "reset": timedelta(hours=1)}

_hasher = PasswordHasher()
# Checked when there is no real hash, so unknown emails take as long as known ones.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe())


def find_user(engine, email):
    """Find a user in any restaurant. Login and resets don't know the restaurant yet."""
    with admin_session(engine) as session:
        return session.scalar(select(User).where(User.email == email.strip().lower()))


def password_problem(password):
    """Why this password can't be used, or None."""
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters."
    if len(password) > MAX_PASSWORD:
        return f"Use at most {MAX_PASSWORD} characters."


def password_matches(user, password):
    """True if this active user has this password. `user` may be None."""
    usable = user is not None and user.active and user.password_hash is not None
    try:
        _hasher.verify(user.password_hash if usable else _DUMMY_HASH, password)
    except (VerificationError, InvalidHashError):
        return False
    return usable


def set_password(session, user, password):
    """Set the password, end the user's sessions and cancel their unused links."""
    problem = password_problem(password)
    if problem:
        raise ValueError(problem)
    user.password_hash = _hasher.hash(password)
    user.session_key = secrets.token_urlsafe(32)
    session.execute(
        update(AccountToken)
        .where(AccountToken.user_id == user.id, AccountToken.used_at.is_(None))
        .values(used_at=utcnow())
    )


def _hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create_token(session, user, purpose):
    """Return a new link token. It can't be read back later."""
    token = secrets.token_urlsafe(32)
    session.add(AccountToken(
        user_id=user.id, purpose=purpose, token_hash=_hash_token(token),
        expires_at=utcnow() + LINK_LIFETIME[purpose],
    ))
    return token


def find_token(engine, token, purpose):
    """Return the usable AccountToken, or None. The token itself tells us the restaurant."""
    with admin_session(engine) as session:
        return session.scalar(
            select(AccountToken)
            .join(User, User.id == AccountToken.user_id)
            .where(
                AccountToken.token_hash == _hash_token(token),
                AccountToken.purpose == purpose,
                AccountToken.used_at.is_(None),
                AccountToken.expires_at > utcnow(),
                User.active,
            )
        )


def use_token(session, found, password):
    """Set the password for a token from find_token(). False if it was used meanwhile."""
    claimed = session.execute(
        update(AccountToken)
        .where(
            AccountToken.id == found.id,
            AccountToken.used_at.is_(None),
            AccountToken.expires_at > utcnow(),
        )
        .values(used_at=utcnow())
    )
    if claimed.rowcount != 1:
        return False
    user = session.get(User, found.user_id)
    set_password(session, user, password)
    record_audit(session, user.id, "invite_accepted" if found.purpose == "invite" else "password_reset")
    return True


def record_audit(session, user_id, action, **details):
    """Add an audit row; the caller commits it with the change. Never pass passwords or tokens."""
    session.add(AuditLog(user_id=user_id, action=action, details=details or None))
