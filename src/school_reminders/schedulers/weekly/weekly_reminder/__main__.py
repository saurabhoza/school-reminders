"""Run the weekly reminder job from the command line."""

import argparse
import logging
import sys
from collections.abc import Sequence
from datetime import date, datetime
from zoneinfo import ZoneInfo

from school_reminders.domain.reminder import SchoolWeek
from school_reminders.email.delivery import DeliveryError, EmailDelivery
from school_reminders.schedulers.weekly.weekly_reminder.scheduler import WeeklyReminderScheduler

logger = logging.getLogger(__package__)


def main(argv: Sequence[str] | None = None) -> int:
    """Run a London calendar week and return the process exit code."""
    parser = argparse.ArgumentParser(description="Send a weekly digest of stored school reminders.")
    parser.add_argument("--week-start", type=date.fromisoformat, help="Monday in YYYY-MM-DD format")
    args = parser.parse_args(argv)
    try:
        if args.week_start is not None:
            try:
                week = SchoolWeek(args.week_start)
            except ValueError as error:
                parser.error(str(error))
        else:
            week = SchoolWeek.upcoming(datetime.now(ZoneInfo("Europe/London")).date())

        logger.info("Starting weekly digest for %s through %s (Europe/London).", week.start, week.end)
        logger.info("Checking SMTP delivery settings.")
        delivery = EmailDelivery.required()
        count = WeeklyReminderScheduler(delivery).send(week)
    except DeliveryError as error:
        logger.error("%s", error.diagnostic)
        return 1
    except ImportError:
        logger.error("Missing dependencies. Run python -m pip install -e .")
        return 1
    except ValueError as error:
        logger.error("%s", error)
        return 1

    logger.info("Weekly reminder run complete. Reminders emailed: %d.", count)
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="[weekly] %(levelname)s %(message)s", stream=sys.stdout)
    raise SystemExit(main())
