"""Which day it is for the person chatting.

The plans are written for the days of a week, so "today" and "tomorrow" mean nothing to
the assistant until it is told the date.
"""

from datetime import date, datetime, timedelta, timezone

from app.services.food_catalog import WEEKDAYS

# Used when the browser does not say what the date is. India has one time zone and no
# summer time, so a fixed offset is enough.
INDIA = timezone(timedelta(hours=5, minutes=30))
# A day the assistant may ask a plan for: by name, or counted from today.
_FROM_TODAY = {"yesterday": -1, "today": 0, "tomorrow": 1}
DAY_CHOICES = (*_FROM_TODAY, *WEEKDAYS)


def users_today(claimed: date | None = None, now: datetime | None = None) -> date:
    """The calendar date where the user is. The browser sends it with each message. It is
    believed only if a clock somewhere in the world could show it now: a local date is never
    more than a day from the date in UTC. Otherwise the date in India is used."""
    now = now or datetime.now(timezone.utc)
    if claimed is not None and abs((claimed - now.date()).days) <= 1:
        return claimed
    return now.astimezone(INDIA).date()


def weekday_of(day: date) -> str:
    return WEEKDAYS[day.weekday()]


def as_day_choice(written: str) -> str | None:
    """What a model wrote for a day ("Tomorrow", " friday ") as one of DAY_CHOICES. None for
    nothing; anything else is returned as it is, to be refused."""
    word = written.strip()
    if not word:
        return None
    return word.lower() if word.lower() in _FROM_TODAY else word.capitalize()


def weekday_asked_for(choice: str, today: date) -> str:
    """One of DAY_CHOICES as the weekday the plans call it: "tomorrow" on a Monday is Tuesday."""
    if choice in _FROM_TODAY:
        return weekday_of(today + timedelta(days=_FROM_TODAY[choice]))
    return choice


def today_line(today: date) -> str:
    """The date as the model is told it, with the weekdays either side of it."""
    one_day = timedelta(days=1)
    return (
        f"Today is {weekday_of(today)}, {today.day} {today:%B %Y}. "
        f"Tomorrow is {weekday_of(today + one_day)} and yesterday was {weekday_of(today - one_day)}."
    )
