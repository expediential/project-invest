import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from project_invest.api.viewer import create_viewer
from project_invest.domain.models import Candle
from project_invest.providers.base import MarketDataProviderError
from project_invest.services.target_frequency import TargetHistory, target_frequency

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
PAIR = "BTC/USDT"

def bars(count):
    return [Candle(symbol=PAIR, timestamp=START + timedelta(minutes=5*i), open=100,
                   high=105 if i % 6 == 1 else 101, low=95 if i % 6 == 4 else 99,
                   close=100, data_source="binance_public_spot") for i in range(count)]


def test_touch_counts_extremes_in_disjoint_windows_in_both_directions():
    candles = bars(180)
    as_of = START + timedelta(minutes=900)
    for target in (210, 190):
        result = target_frequency(candles, PAIR, 200, target, 15, as_of)
        assert (result["samples"], result["touches"]) == (60, 30)
        assert result["touch_frequency"] == result["miss_frequency"] == .5
    equal = target_frequency(candles, PAIR, 200, 200, 5, as_of)
    assert equal["touches"] == equal["samples"] == 180
    assert target_frequency(candles, PAIR, 200, 220, 15, as_of)["touches"] == 0


def test_skips_gaps_unfinished_windows_and_wrong_sources():
    candles = bars(180)
    candles.pop(0)
    candles[4].data_source = "mock"
    result = target_frequency(candles, PAIR, 100, 105, 15, START + timedelta(minutes=899))
    assert result["samples"] == 57
    with pytest.raises(MarketDataProviderError, match="30 complete"):
        target_frequency(candles, PAIR, 100, 105, 60, START + timedelta(days=1))


def test_history_coalesces_fetches_and_checks_latest_completed_bar(monkeypatch):
    candles = bars(2016)
    now = START + timedelta(days=7)
    monkeypatch.setattr("project_invest.services.target_frequency.utc_now", lambda: now)
    class Provider:
        calls = 0
        async def fetch_candles(self, symbol, interval, count):
            self.calls += 1
            return candles
    provider = Provider()
    cache = TargetHistory(provider)
    async def check():
        missing = candles.pop(1)
        with pytest.raises(MarketDataProviderError, match="incomplete week"):
            await cache.candles(PAIR)
        candles.insert(1, missing)
        await asyncio.gather(cache.candles(PAIR), cache.candles(PAIR))
        assert provider.calls == 2
    asyncio.run(check())
    now += timedelta(minutes=5)
    with pytest.raises(MarketDataProviderError, match="latest completed"):
        asyncio.run(cache.candles(PAIR))


def test_phone_viewer_only_forwards_validated_target_inputs():
    seen = []
    def host(request):
        seen.append(request)
        return httpx.Response(200, json={"samples": 42}, headers={"X-Invest-Viewer": "crypto-v1"})
    upstream = httpx.AsyncClient(base_url="http://localhost", transport=httpx.MockTransport(host))
    path = "/api/market/target-frequency"
    params = {"symbol": PAIR, "target": "105", "minutes": "15"}
    try:
        with TestClient(create_viewer(upstream, "test")) as client:
            assert client.get(path, params=params).status_code == 401
            client.auth = ("viewer", "test")
            for invalid in ({"target": "NaN"}, {"minutes": "0"}, {"symbol": "unknown"}, {"extra": "1"}):
                assert client.get(path, params=params | invalid).status_code == 422
            assert not seen
            assert client.get(path, params=params).json() == {"samples": 42}
            assert seen[0].url.params["symbol"] == PAIR and "authorization" not in seen[0].headers
    finally:
        asyncio.run(upstream.aclose())
