import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import httpx
import pytest

from project_invest.api.app import app
from project_invest.api.viewer import create_viewer
from project_invest.domain.models import Candle
from project_invest.providers.base import MarketDataProviderError
from project_invest.services.market_quotes import MarketQuote
from project_invest.services.target_frequency import TargetHistory, target_frequency
from project_invest.services.target_memory import TargetMemory

NOW = datetime(2026, 10, 8, tzinfo=timezone.utc)
MIN = timedelta(minutes=1)
PAIR = "BTC/USDT"
PATH = "/api/market/target-frequency"


def history(count):
    return [Candle(symbol=PAIR, timestamp=NOW - (count-i)*MIN, open=100, low=99,
                   high=105 if i % 5 < 2 else 101, close=100, data_source="binance_public_spot")
            for i in range(count)]


def test_custom_excludes_crossing_during_lead_and_prices_after_cutoff():
    rows = history(500)
    result = target_frequency(rows, PAIR, 100, 104, 3, NOW, start_at=NOW+2*MIN)
    assert result["samples"] == 100
    assert result["touches"] == 0
    assert result["expires_at"] == NOW+5*MIN
    rows.append(rows[0].model_copy(update={"timestamp":NOW}))
    assert result == target_frequency(rows, PAIR, 100, 104, 3, NOW, start_at=NOW+2*MIN)
    rows[2].high = 105
    assert target_frequency(rows, PAIR, 100, 104, 3, NOW, start_at=NOW+2*MIN)["touches"] == 1
    assert target_frequency(rows, PAIR, 100, 104, 3, NOW, start_at=NOW+2*MIN, mode="close")["touches"] == 0


def test_minute_cache_catches_up_without_fetching_another_week(monkeypatch):
    now = NOW
    monkeypatch.setattr("project_invest.services.target_frequency.utc_now", lambda: now)
    rows = history(7*1440)
    async def fetch(symbol, interval, count):
        nonlocal now
        if count == 1:
            return [rows[-1].model_copy(update={"timestamp":NOW})]
        now += MIN
        return rows
    provider = SimpleNamespace(fetch_candles=AsyncMock(side_effect=fetch))
    cache = TargetHistory(provider, minute_bars=True)
    updated = asyncio.run(cache.candles(PAIR))
    assert len(updated) == 7*1440 and updated[-1].timestamp == NOW
    provider.fetch_candles.assert_awaited_with(PAIR, "1m", 1)


def test_future_and_completed_checks_through_phone(tmp_path, monkeypatch):
    now = NOW
    monkeypatch.setattr("project_invest.api.app._utc_now", lambda: now)
    monkeypatch.setattr("project_invest.services.target_memory.utc_now", lambda: now)
    provider = SimpleNamespace(verified_market_time=AsyncMock(return_value=NOW.timestamp()),
                               target_extremes=AsyncMock(return_value=(99, 106, 104)))
    memory = TargetMemory(tmp_path, provider)
    minute = SimpleNamespace(provider=provider, candles=AsyncMock(return_value=history(7*1440)))
    quote = MarketQuote(symbol=PAIR, currency="USDT", price=100, observed_at=NOW, received_at=NOW,
                        market_state="open", source="binance_public_spot", note="test")
    feed = SimpleNamespace(symbols=[PAIR], quotes={PAIR: quote}, errors={})
    config = SimpleNamespace(remote_auth_required=False, market_data_provider="binance", execution_mode="paper")
    for name, obj in (("container", SimpleNamespace(settings=config)), ("target_history", minute),
                      ("minute_history", minute), ("target_memory", memory), ("quote_feed", feed)):
        monkeypatch.setattr(app.state, name, obj, raising=False)
    start = NOW + 2*MIN
    end = start + 3*MIN
    ist = timezone(timedelta(hours=5, minutes=30))
    params = {"symbol": PAIR, "target": 104, "start_at":start.astimezone(ist).isoformat(),
              "end_at":end.astimezone(ist).isoformat(), "mode":"close"}
    upstream = httpx.AsyncClient(base_url="http://localhost", transport=httpx.ASGITransport(app=app))
    try:
        with TestClient(create_viewer(upstream, "test")) as client:
            client.auth = ("viewer", "test")
            for invalid in ({"minutes":"5"}, {"end_at":start.isoformat()}, {"start_at":"2026-10-08T00:02"},
                            {"end_at":(end+timedelta(seconds=1)).isoformat()}, {"mode":"unknown"},
                            {"start_at":(NOW-MIN).isoformat()}, {"end_at":(NOW+121*MIN+2*MIN).isoformat()},
                            {"start_at":(NOW+240*MIN).isoformat(), "end_at":(NOW+241*MIN).isoformat()}):
                assert client.get(PATH, params=params | invalid).status_code == 422
            minute.candles.assert_not_awaited()
            result = client.get(PATH, params=params).json()
            assert datetime.fromisoformat(result["forecast_at"]) == start
            assert datetime.fromisoformat(result["expires_at"]) == end
            assert result["horizon_minutes"] == 3 and result["lead_minutes"] == 2
            now = end + MIN
            actual = client.get(PATH, params=params).json()
            assert actual["actual"] and actual["final_price"] == 104 and actual["high"] == 106
            assert "forecast_probability" not in actual
            minute.candles.assert_awaited_once()
    finally:
        asyncio.run(upstream.aclose())
    asyncio.run(memory.settle())
    provider.target_extremes.assert_awaited_with(PAIR, start, end)
    assert memory.outcome(result["forecast_id"])["hit"] is True
    with pytest.raises(MarketDataProviderError, match="started"):
        memory.record({"forecast_method":"volatility", "reference_price":100, "reference_at":now,
                       "target":101, "horizon_minutes":3, "start_at":start, "symbol":PAIR, "lead_minutes":2})
