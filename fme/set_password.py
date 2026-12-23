"""Set a manager's password from the terminal, including the first one.

    python -m fme.set_password maria@pizzo.example
"""
import argparse
from getpass import getpass

from fme.db import make_engine, shop_session
from fme.models import User
from fme.security import find_user, record_audit, set_password


def set_manager_password(engine, email, password):
    found = find_user(engine, email)
    if found is None or found.role != "manager":
        raise ValueError("No manager has that email. Managers reset staff passwords on the Staff page.")
    with shop_session(engine, found.restaurant_id) as session:
        user = session.get(User, found.id)
        set_password(session, user, password)
        record_audit(session, user.id, "password_set", by="terminal")
        session.commit()


def main():
    parser = argparse.ArgumentParser(description="Set a manager's password.")
    parser.add_argument("email")
    email = parser.parse_args().email
    password = getpass("New password: ")
    if getpass("Again: ") != password:
        raise SystemExit("The passwords don't match.")
    try:
        set_manager_password(make_engine(), email, password)
    except ValueError as error:
        raise SystemExit(str(error))
    print("Password set. Any open sessions were ended.")


if __name__ == "__main__":
    main()
