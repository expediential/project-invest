"""Versioned NSE cash-market schedule and historical availability assumptions."""
from datetime import date, datetime, time, timedelta, timezone

from project_invest.domain.instruments import HistoricalBar, IST, NSECalendar

CALENDAR_VERSION = "NSE-CM-2025-v1"
EQUITY_PUBLICATION_LAG = timedelta(minutes=15)
CALENDAR_SOURCES = [f"https://nsearchives.nseindia.com/content/circulars/{ref}.pdf"
                    for ref in ("CMTR65587", "CMTR65729", "CMTR70319")]


def verified_nse_calendar() -> NSECalendar:
    holidays = {date.fromisoformat("2025-" + day) for day in (
        "02-26", "03-14", "03-31", "04-10", "04-14", "04-18", "05-01",
        "08-15", "08-27", "10-02", "10-21", "10-22", "11-05", "12-25")}
    return NSECalendar(holidays, {2025}, {
        date(2025, 2, 1): (time(9, 15), time(15, 30)),
        date(2025, 10, 21): (time(13, 45), time(14, 45)),
    })


def sessions(start: date, end: date):
    calendar = verified_nse_calendar()
    while start < end:
        session = calendar.session(start)
        if session:
            yield start, session
        start += timedelta(days=1)


def equity_daily_bar(timestamp: datetime, prices: dict, now: datetime) -> dict | None:
    if timestamp.tzinfo is None or now.tzinfo is None:
        raise ValueError("Aware timestamps required")
    session = verified_nse_calendar().session(timestamp.astimezone(IST).date())
    if session is None:
        raise ValueError("Equity observation falls outside a verified trading session")
    opening, closing = session
    available = closing + EQUITY_PUBLICATION_LAG
    if available > now:
        return None
    bar = HistoricalBar(open_time=opening, available_at=available, **prices)
    return {**bar.model_dump(mode="json"), "event_time": timestamp.astimezone(timezone.utc).isoformat(),
            "candle_close_time": closing.isoformat(), "publication_time": None,
            "first_observed_at": now.isoformat(), "availability_basis": "assumed session close plus 15 minutes"}
