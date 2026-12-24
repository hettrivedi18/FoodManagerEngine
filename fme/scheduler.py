"""Runs the nightly retrain and the Morning Check. Keep one copy running next to the web app:

    python -m fme.scheduler

Every minute it looks at each shop's own clock and runs what is due and not done yet, so a restart or
a late start catches up, and a change of time zone or check time needs nothing else.
"""
import logging
from datetime import time

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from fme.db import admin_session, make_engine, shop_session
from fme.forecast import retrain
from fme.models import ForecastBacktest, Restaurant, RestaurantSettings
from fme.morning import find_brief, run_morning_check
from fme.shop import shop_now

RETRAIN_AT = time(3, 0)
CHECK_AT = time(9, 0)  # for a shop with no settings saved yet; its clock is UTC
log = logging.getLogger(__name__)


def tick(engine):
    """Do what's due in every shop. A problem in one shop doesn't stop the others."""
    with admin_session(engine) as session:
        shops = session.scalars(select(Restaurant.id).order_by(Restaurant.id)).all()
    for shop_id in shops:
        for job in (nightly, morning):
            with shop_session(engine, shop_id) as session:
                try:
                    if job(session):
                        session.commit()
                        log.info("%s done for shop %s", job.__name__, shop_id)
                except IntegrityError:
                    session.rollback()  # someone tapped "Run check now" at the same moment
                except Exception:
                    session.rollback()
                    log.exception("%s failed for shop %s", job.__name__, shop_id)


def nightly(session):
    now = shop_now(session)
    if now.time() < RETRAIN_AT or session.scalar(
            select(ForecastBacktest.id).where(ForecastBacktest.trained_on == now.date()).limit(1)):
        return False
    retrain(session, now.date())
    return True


def morning(session):
    now, at = shop_now(session), session.scalar(select(RestaurantSettings.morning_check_time)) or CHECK_AT
    if now.time() < at or find_brief(session, now.date()):
        return False
    run_morning_check(session, now.date())
    return True


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    engine = make_engine()
    tick(engine)
    scheduler = BlockingScheduler(timezone="UTC")
    scheduler.add_job(tick, CronTrigger(minute="*", timezone="UTC"), [engine], max_instances=1, coalesce=True)
    print("Morning Check scheduler is running. Press Ctrl+C to stop.", flush=True)
    try:
        scheduler.start()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
