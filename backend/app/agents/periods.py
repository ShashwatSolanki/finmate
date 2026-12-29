"""Resolve inclusive spending periods shared by chat and expense invoices."""
import calendar
import re
from datetime import date, timedelta, datetime

from app.agents.text_utils import strip_specialist_observations

_DATE = r"(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{1,2} [a-z]{3,9} \d{4}|[a-z]{3,9} \d{1,2},? \d{4})"
_RANGE = re.compile(rf"\b(?:from |between )?({_DATE})\s*(?:to|through|until|and|–| - )\s*({_DATE})\b", re.I)
_RELATIVE = re.compile(r"\b(?:today|yesterday|(?:this|last|prior|previous|current|past) (?:week|month|year)|(?:past|last|previous) \d{1,5} (?:day|week|month)s?|all[- ]time)\b", re.I)


class InvalidPeriod(ValueError):
    pass


def parse_day(raw: str) -> date:
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y"):
        try:
            return datetime.strptime(raw.replace(",", ""), fmt).date()
        except ValueError:
            pass
    raise InvalidPeriod("Please use a valid date, such as 2026-01-31.")


def is_period(text: str) -> bool:
    return bool(_RELATIVE.fullmatch(text) or _NAMED_MONTH.fullmatch(text)
                or _RANGE.fullmatch(text) or re.fullmatch(_DATE, text, re.I))


def _specific_period(text: str, today: date) -> tuple[date, date, str] | None:
    span = _RANGE.search(text)
    if span:
        start, end = map(parse_day, span.groups())
        if end < start:
            raise InvalidPeriod("The start date comes after the end date. Which dates should I use?")
        return start, end, start.isoformat() if start == end else f"{start.isoformat()} to {end.isoformat()}"
    day = re.search(rf"\b(?:(?:on|since|from)\s+)?({_DATE})\b", text)
    if day:
        start = parse_day(day[1])
        if not day[0].startswith(("from ", "since ")):
            return start, start, start.isoformat()
        if start > today:
            raise InvalidPeriod("Please choose a start date on or before today.")
        return start, today, f"{start.isoformat()} to {today.isoformat()}"
    months = re.search(r"\b(?:past|previous|last)\s+(\d+)\s+months?\b", text)
    if months:
        if len(months[1]) > 4 or not 1 <= int(months[1]) <= 1200:
            raise InvalidPeriod("Please choose a period between one and 1,200 months.")
        count = int(months[1])
        year, index = divmod(today.year*12 + today.month-1 - count, 12)
        start = date(year, index+1, 1)
        end = today.replace(day=1) - timedelta(days=1)
        return start, end, f"last {count} complete calendar " + ("month" if count == 1 else "months")
    days = re.search(r"\b(?:past|previous|last)\s+(\d+)\s+(days?|weeks?)\b", text)
    if days:
        if len(days[1]) > 5:
            raise InvalidPeriod("Please specify a shorter date range.")
        count = int(days[1]) * (7 if days[2].startswith("week") else 1)
        if not 1 <= count <= 36525:
            raise InvalidPeriod("Please choose a period between one day and 100 years.")
        return today - timedelta(days=count-1), today, f"last {days[1]} {days[2]}"
    if re.search(r"\byesterday\b", text):
        yesterday = today - timedelta(days=1)
        return yesterday, yesterday, "yesterday"
    if re.search(r"\b(?:last|prior|previous|this|current) week\b", text):
        monday = today - timedelta(days=today.weekday())
        if re.search(r"\b(?:last|prior|previous) week\b", text):
            return monday - timedelta(days=7), monday - timedelta(days=1), "last week"
        return monday, today, "this week"
    if re.search(r"\bpast week\b", text):
        return today - timedelta(days=6), today, "last 7 days"
    if re.search(r"\bpast year\b", text):
        return today - timedelta(days=364), today, "last 365 days"
    if re.search(r"\b(?:last|prior|previous|this|current) year\b", text):
        if re.search(r"\b(?:last|prior|previous) year\b", text):
            return date(today.year-1, 1, 1), date(today.year-1, 12, 31), "last year"
        return date(today.year, 1, 1), today, "this year"
    if re.search(r"\btoday\b", text) and not _CURRENT_MONTH.search(text):
        return today, today, "today"
    return None


_PRIOR_MONTH = re.compile(
    r"\b(?:previous|prior|last|most recent)\s+(?:(?:full|complete)\s+)?(?:calendar\s+)?month\b", re.I
)
_CURRENT_MONTH = re.compile(r"\b(?:this|current)\s+(?:calendar\s+)?month\b|\bmonth to date\b", re.I)


def _is_month_comparison_request(message: str) -> bool:
    text = strip_specialist_observations(message).casefold()
    return bool(
        re.search(r"\bmonth[- ]over[- ]month\b", text)
        or (_PRIOR_MONTH.search(text) and _CURRENT_MONTH.search(text))
        or (
            re.search(r"\bcompare\b", text)
            and re.search(
                r"\b(?:previous|prior|last|most recent complete|complete)\b.{0,60}\bmonth\b",
                text,
            )
            and re.search(
                r"\b(?:month before|before it|two months|preceding month|prior month)\b",
                text,
            )
        )
    )


_NAMED_MONTH = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+((?:19|20)\d{2})\b",
    re.I,
)


def _expense_window(message: str, today: date) -> tuple[date, date, str]:
    """Resolve an inclusive date or period, defaulting to the last 30 dates."""
    text = message.casefold()
    specific = _specific_period(text, today)
    if specific:
        start, end, label = specific
        if re.match(r"\d{4}-", label):
            return start, end, label
        return start, end, f"{label} ({start.isoformat()} to {end.isoformat()})"
    months = _NAMED_MONTH.findall(text)
    if re.search(r"\b(?:all[- ]time|ever spent|since the beginning)\b", text):
        return date.min, today, "all time"
    if len(months) == 1:
        name, year = months[0]
        month = "jan feb mar apr may jun jul aug sep oct nov dec".split().index(name[:3]) + 1
        start = date(int(year), month, 1)
        end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
        return start, end, f"{start:%B %Y} ({start.isoformat()} to {end.isoformat()})"
    if _PRIOR_MONTH.search(text) or "past month" in text or re.search(r"\bmonth before (?:it|this)\b", text):
        current_start = date(today.year, today.month, 1)
        end = current_start - timedelta(days=1)
        start = date(end.year, end.month, 1)
        return start, end, f"previous calendar month ({start.isoformat()} to {end.isoformat()})"
    if _CURRENT_MONTH.search(text):
        start = date(today.year, today.month, 1)
        return start, today, f"current calendar month ({start.isoformat()} to {today.isoformat()})"
    start = today - timedelta(days=29)
    return start, today, f"last 30 days ({start.isoformat()} to {today.isoformat()})"


def _previous_calendar_months(today: date) -> tuple[tuple[date, date, str], tuple[date, date, str]]:
    """Return (most recent complete month, month before that), both inclusive."""
    this_month_start = date(today.year, today.month, 1)
    newer_end = this_month_start - timedelta(days=1)
    newer_start = date(newer_end.year, newer_end.month, 1)
    older_end = newer_start - timedelta(days=1)
    older_start = date(older_end.year, older_end.month, 1)
    newer = (newer_start, newer_end, newer_start.strftime("%B %Y"))
    older = (older_start, older_end, older_start.strftime("%B %Y"))
    return newer, older
