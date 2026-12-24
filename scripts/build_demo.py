"""Build the public demo's files in public-demo/: a clean demo shop and its forecasts.

    python -m scripts.build_demo

Render runs this on every deploy. It never touches pizzo.db.
"""
import os
import pickle
import shutil
from pathlib import Path

from alembic import command
from alembic.config import Config

from fme import forecast
from fme.db import make_engine
from fme.seed import seed

ROOT = Path(__file__).resolve().parent.parent
PAGES = ("/today", "/forecast", "/forecast/week", "/dough", "/schedule", "/orders", "/deals")


def make_database(path):
    before = os.environ.get("PIZZO_DB_URL")
    os.environ["PIZZO_DB_URL"] = f"sqlite:///{path}"  # the migrations read it from here
    try:
        command.upgrade(Config(ROOT / "alembic.ini"), "head")
        engine = make_engine()
        seed(engine, demo=True)
        engine.dispose()
    finally:
        if before is None:
            del os.environ["PIZZO_DB_URL"]
        else:
            os.environ["PIZZO_DB_URL"] = before


def make_predictions():
    """Every prediction the main pages ask for, so the server doesn't train models for each start."""
    from fme.web import create_app

    app, made, predict_once = create_app(), {}, forecast.predict_once

    def remember(*asked):
        made[asked] = predict_once(*asked)
        return made[asked]

    forecast.predict_once = remember
    try:
        visitor = app.test_client()
        visitor.post("/demo", base_url="https://localhost")
        for page in PAGES:
            reply = visitor.get(page, base_url="https://localhost")
            if reply.status_code != 200:
                raise SystemExit(f"{page} answered {reply.status_code}")
        visitor.post("/logout", base_url="https://localhost")
    finally:
        forecast.predict_once = predict_once
    app.extensions["engine"].dispose()
    return made


def build(folder):
    folder.mkdir(parents=True, exist_ok=True)
    clean, predictions = folder / "clean.db", folder / "predictions.pickle"
    clean.unlink(missing_ok=True)
    make_database(clean)
    predictions.write_bytes(pickle.dumps({}))
    made = make_predictions()
    predictions.write_bytes(pickle.dumps(made))
    shutil.rmtree(folder / "copies", ignore_errors=True)
    return len(made)


def main():
    folder = Path(os.environ.get("PUBLIC_DEMO_DIR") or ROOT / "public-demo")
    os.environ.update(PUBLIC_DEMO="true", PUBLIC_DEMO_DIR=str(folder))
    # Only signs the build's own visit. The server gets its real key from Render.
    os.environ.setdefault("SECRET_KEY", os.urandom(32).hex())
    os.environ.setdefault("BASE_URL", "https://localhost")
    print(f"The demo is ready in {folder}, with {build(folder)} predictions.")


if __name__ == "__main__":
    main()
