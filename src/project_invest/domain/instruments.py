"""Asset identities and explicit completed-bar availability contracts."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

RESOLUTIONS = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400}
IST = timezone(timedelta(hours=5, minutes=30))


class Instrument(BaseModel):
    instrument_id: str
    asset_class: Literal["equity", "crypto_spot"]
    venue: str
    native_symbol: str
    base_currency: str
    quote_currency: str
    calendar: str
    timezone: str
    provider: str
    status: str = "unverified"
    price_tick: Decimal | None = None
    quantity_step: Decimal | None = None
    minimum_quantity: Decimal | None = None
    minimum_notional: Decimal | None = None
    resolutions: list[str] = Field(default_factory=lambda: list(RESOLUTIONS))


class HistoricalBar(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    open_time: AwareDatetime
    available_at: AwareDatetime
    open: float = Field(gt=0)
    high: float = Field(gt=0)
    low: float = Field(gt=0)
    close: float = Field(gt=0)
    volume: float = Field(ge=0)

    @field_validator("open", "high", "low", "close", "volume", mode="before")
    @classmethod
    def reject_boolean_measurement(cls, value):
        if isinstance(value, bool):
            raise ValueError("Boolean OHLCV measurement")
        return value

    @model_validator(mode="after")
    def valid_ohlc(self):
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("Inconsistent OHLC prices")
        if self.available_at <= self.open_time:
            raise ValueError("Bar availability must follow its opening")
        return self


class NSECalendar:
    """Explicit annual holiday coverage; unknown years cannot imply an open market.

    Special sessions/closures override regular weekday 09:15–15:30 IST hours.
    Callers supply exchange-verified holidays and special sessions, not inferred dates.
    """
    def __init__(self, holidays: set[date], covered_years: set[int], special_sessions=None):
        self.holidays = holidays
        self.covered_years = covered_years
        self.special_sessions = special_sessions or {}

    def session(self, day: date) -> tuple[datetime, datetime] | None:
        if day.year not in self.covered_years:
            raise ValueError("NSE calendar coverage unavailable for this year")
        if day in self.special_sessions:
            hours = self.special_sessions[day]
            return None if hours is None else tuple(datetime.combine(day, t, IST).astimezone(timezone.utc) for t in hours)
        if day.weekday() >= 5 or day in self.holidays:
            return None
        return (datetime.combine(day, time(9, 15), IST).astimezone(timezone.utc),
                datetime.combine(day, time(15, 30), IST).astimezone(timezone.utc))
