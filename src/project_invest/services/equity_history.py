from datetime import datetime, timezone
import re

from project_invest.domain.instruments import IST, Instrument
from project_invest.providers.yahoo import YahooFinanceProvider
from project_invest.services.market_time import CALENDAR_SOURCES, CALENDAR_VERSION, equity_daily_bar, sessions


async def ingest_equity(atlas, specification: dict, provider=None) -> str:
    symbol = specification["symbol"].upper()
    if not re.fullmatch(r"[A-Z0-9&.-]{1,30}\.NS", symbol):
        raise ValueError("An NSE Yahoo symbol ending .NS is required")
    start = datetime.fromisoformat(specification["start"]).date()
    end = datetime.fromisoformat(specification["end"]).date()
    if start >= end or (end - start).days > 366:
        raise ValueError("Equity snapshot must cover 1–366 days")
    expected = dict(sessions(start, end))  # Fail before network on uncovered calendar years.
    provider = provider or YahooFinanceProvider()
    payload = await provider._fetch_payload(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}", {
        "period1": int(datetime.combine(start, datetime.min.time(), IST).timestamp()),
        "period2": int(datetime.combine(end, datetime.min.time(), IST).timestamp()),
        "interval": "1d", "events": "div,splits", "includePrePost": "false"})
    chart = payload.get("chart") or {}
    if chart.get("error") or not chart.get("result"):
        raise ValueError("Yahoo could not provide equity history")
    result = chart["result"][0]
    meta = result.get("meta") or {}
    if (meta.get("symbol") or "").upper() != symbol or meta.get("currency") != "INR":
        raise ValueError("Yahoo equity history does not match the requested symbol and INR currency")
    quote = result["indicators"]["quote"][0]
    now = datetime.now(timezone.utc)
    bars = {}
    for index, ts in enumerate(result.get("timestamp", [])):
        event = datetime.fromtimestamp(ts, timezone.utc)
        day = event.astimezone(IST).date()
        if day not in expected:
            continue
        prices = {key: quote[key][index] for key in ("open", "high", "low", "close", "volume")}
        if any(value is None for value in prices.values()):
            continue
        bar = equity_daily_bar(event, prices, now)
        if bar:
            if day in bars and bars[day] != bar:
                raise ValueError("Conflicting equity daily bars")
            bars[day] = bar
    if not bars:
        raise ValueError("No completed Yahoo equity observations")
    action_days = sorted({datetime.fromtimestamp(int(event["date"]), timezone.utc).astimezone(IST).date().isoformat()
                          for group in result.get("events", {}).values() for event in group.values()})
    instrument = Instrument(instrument_id=f"NSE:EQUITY:{symbol}", asset_class="equity", venue="NSE", native_symbol=symbol,
        base_currency="INR", quote_currency="INR", calendar=CALENDAR_VERSION, timezone="Asia/Kolkata", provider="yahoo", resolutions=["1d"])
    manifest = {"schema_version": 2, "specification": {"symbol": symbol, "start": str(start), "end": str(end), "interval": "1d"},
        "instrument": instrument.model_dump(mode="json"), "calendar_version": CALENDAR_VERSION, "calendar_sources": CALENDAR_SOURCES,
        "bars": [bars[day] for day in sorted(bars)], "corporate_action_dates": action_days,
        "missing_sessions": [str(day) for day in expected if day not in bars],
        "warnings": ["Historical revised Yahoo prices; publication latency is assumed, not observed.",
                     "Corporate-action sessions must be excluded from gap studies; no total-return adjustment is claimed."]}
    return "atlas-dataset:" + atlas.save_dataset(manifest)
