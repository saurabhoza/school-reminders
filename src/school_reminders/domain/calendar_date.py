"""Parse the calendar date wording retained from a school notice."""

import re
from dataclasses import dataclass
from datetime import date, datetime


_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_WEEKDAY_PREFIX = re.compile(
    r"^(Mon(?:day)?|Tue(?:sday)?|Wed(?:nesday)?|Thu(?:rsday)?|Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?)"
    r"\.?\s*,?\s+", re.I,
)
_NAMED_MONTH_FORMATS = ("%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y")


@dataclass(frozen=True)
class CalendarDate:
    """A date quote with an optional explicit year and weekday."""

    day: int
    month: int
    year: int | None
    weekday: int | None

    def resolve(self, received_on: date | None) -> date | None:
        """Use the source's September–August school year for yearless dates."""
        year = self.year
        if year is None:
            if received_on is None:
                return None
            school_year_start = received_on.year - (received_on.month < 9)
            year = school_year_start + (self.month < 9)
        try:
            result = date(year, self.month, self.day)
        except ValueError:
            return None
        if self.year is None and received_on is not None and result < received_on:
            return None
        if self.weekday is not None and result.weekday() != self.weekday:
            return None
        return result


def parse_calendar_date(text: str) -> CalendarDate | None:
    """Parse the supported formats while leaving an absent year unresolved."""
    text = text.strip()
    prefix = _WEEKDAY_PREFIX.match(text)
    weekday = None
    if prefix:
        weekday = _WEEKDAYS.index(prefix[1][:3].lower())
        text = text[prefix.end():]
    text = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", text, flags=re.I)
    text = re.sub(r"\bSept\b", "Sep", text, flags=re.I)
    text = " ".join(text.replace(",", " ").split())
    numeric = text.replace(".", "/").replace("-", "/")
    for value, formats, with_year in (
        (numeric, ("%Y/%m/%d", "%d/%m/%Y", "%d/%m/%y"), True),
        (numeric + "/2000", ("%d/%m/%Y",), False),
        (text, _NAMED_MONTH_FORMATS, True),
        (text + " 2000", _NAMED_MONTH_FORMATS, False),
    ):
        for fmt in formats:
            try:
                parsed = datetime.strptime(value, fmt)
            except ValueError:
                continue
            return CalendarDate(parsed.day, parsed.month, parsed.year if with_year else None, weekday)
    return None
