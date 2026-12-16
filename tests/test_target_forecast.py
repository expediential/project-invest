from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest

from project_invest.api.app import app
from project_invest.domain.models import Candle
from project_invest.providers.base import MarketDataProviderError
from project_invest.services.market_quotes import MarketQuote
from project_invest.services.target_frequency import BAR, WEEK_BARS, target_frequency

NOW = datetime(2026, 11, 8, tzinfo=timezone.utc)
SYMBOL = "BTC/USDT"
PARAMS = {"symbol": SYMBOL, "target": 102, "minutes": "15"}


def candles(n=WEEK_BARS):
    return [Candle(symbol=SYMBOL, timestamp=NOW - (n-i)*BAR, open=100, high=102 if i%7==0 else 101,
                   low=98, close=100.5, data_source="binance_public_spot") for i in range(n)]


def test_forecast_has_no_future_information_or_false_certainty():
    rows = candles()
    def forecast(data):
        return target_frequency(data, SYMBOL, 100, 105, 15, NOW, require_week=True)
    result = forecast(rows)
    assert result["touches"] == 0
    assert 0 < result["forecast_probability"] < .01
    assert result["forecast_miss_probability"] + result["forecast_probability"] == 1
    assert result["validation"]["samples"] == 642
    assert result["expires_at"] == NOW + timedelta(minutes=15)
    future = rows[-1].model_copy(update={"timestamp": NOW, "high": 200})
    assert forecast(rows + [future]) == result
    with pytest.raises(MarketDataProviderError):
        forecast(rows[1:])
    with pytest.raises(MarketDataProviderError):
        forecast(rows + [rows[-1]])
    equal = target_frequency(rows, SYMBOL, 100, 100, 60, NOW)
    assert equal["forecast_method"] == "already_reached" and equal["forecast_probability"] == 1


def test_first_scored_window_cannot_change_its_own_forecast():
    rows = candles(31)
    prior = target_frequency(rows[:-1], SYMBOL, 100, 102, 5, NOW-BAR)
    for high, hit in [(101, 0), (102, 1)]:
        rows[-1].high = high
        evaluation = target_frequency(rows, SYMBOL, 100, 102, 5, NOW)["validation"]
        assert evaluation["samples"] == 1
        assert evaluation["brier_score"] == pytest.approx((prior["forecast_probability"] - hit)**2)
        assert evaluation["baseline_brier_score"] == pytest.approx((prior["touch_frequency"] - hit)**2)


def test_recent_volatility_changes_forecast_without_changing_historical_count():
    rows = candles()
    for i, bar in enumerate(rows):
        active = (i // 72) % 2 == 1
        bar.high = 104 if active else 101
        bar.close = 102 if active else 100
    active = target_frequency(rows, SYMBOL, 100, 103, 15, NOW)
    farther = target_frequency(rows, SYMBOL, 100, 105, 15, NOW)
    for bar in rows[-12:]:
        bar.close = 100
    quiet = target_frequency(rows, SYMBOL, 100, 103, 15, NOW)
    assert active["touch_frequency"] == quiet["touch_frequency"] == .5
    assert active["forecast_probability"] > .5 > quiet["forecast_probability"]
    assert farther["forecast_probability"] < active["forecast_probability"]


def test_host_rechecks_venue_and_refuses_unusable_or_partial_data(monkeypatch):
    quote = MarketQuote(symbol=SYMBOL, price=100, currency="USDT", observed_at=NOW,
                        received_at=NOW, market_state="open", source="binance_public_spot", note="fixture")
    fallback = quote.model_copy(update={"source":"OKX spot", "price":99})
    feed = SimpleNamespace(quotes={SYMBOL:fallback}, symbols=[SYMBOL], errors={})
    provider = SimpleNamespace(fetch_quote=AsyncMock(return_value=quote))
    history = SimpleNamespace(candles=AsyncMock(return_value=candles()), provider=provider)
    container = SimpleNamespace(settings=SimpleNamespace(remote_auth_required=False))
    for key, value in (("container",container), ("target_history", history), ("quote_feed",feed)):
        monkeypatch.setattr(app.state, key, value, raising=False)
    monkeypatch.setattr("project_invest.api.app._utc_now", lambda: NOW)
    client = TestClient(app)
    path = "/api/market/target-frequency"
    response = client.get(path, params=PARAMS)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json()["reference_price"] == 100
    provider.fetch_quote.assert_awaited_once_with(SYMBOL)
    # A recent quote from the previous candle needs a fresh exchange read.
    feed.quotes[SYMBOL] = quote.model_copy(update={"observed_at": NOW-timedelta(seconds=1)})
    assert client.get(path, params=PARAMS).status_code == 200
    assert provider.fetch_quote.await_count == 2
    feed.quotes[SYMBOL] = fallback
    for changes in ({"observed_at": NOW-timedelta(seconds=20)}, {"observed_at": NOW+BAR},
                    {"symbol":"SOL/USDT"}, {"source":"OKX spot"}, {"market_state":"closed"}):
        provider.fetch_quote.return_value = quote.model_copy(update=changes)
        assert client.get(path, params=PARAMS).status_code == 503
    feed.quotes[SYMBOL] = quote
    history.candles.return_value = candles()[:-1]
    assert client.get(path, params=PARAMS).status_code == 503
