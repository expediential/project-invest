import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from project_invest.domain.models import Candle
from project_invest.providers.base import MarketDataProviderError
from project_invest.services.automatic_targets import AutomaticTargets, PAIRS
from project_invest.services.market_quotes import MarketQuote
from project_invest.services.target_frequency import BAR, WEEK_BARS, TargetHistory
from project_invest.services.target_memory import TargetMemory

NOW = datetime(2026, 10, 8, tzinfo=timezone.utc)


def market(now):
    async def candles(symbol, interval, count):
        return [Candle(symbol=symbol, timestamp=now() - (count-i)*BAR, data_source="binance_public_spot",
                       open=100, high=101, low=99, close=100 if i % 2 else 99.5) for i in range(count)]

    async def quote(symbol):
        return MarketQuote(symbol=symbol, price=100, currency="USDT", observed_at=now(), received_at=now(),
                           source="binance_public_spot", note="test", market_state="open")

    async def market_time():
        return now().timestamp()

    return SimpleNamespace(fetch_candles=AsyncMock(side_effect=candles), fetch_quote=quote,
                           verified_market_time=market_time, target_extremes=AsyncMock(return_value=(99, 101, 99.8)))


def test_automatic_forecasts_survive_restart_and_learn_without_requests(tmp_path, monkeypatch):
    now = NOW
    for name in ("automatic_targets", "target_frequency", "target_memory"):
        monkeypatch.setattr("project_invest.services."+name+".utc_now", lambda: now)
    provider = market(lambda: now)
    history = TargetHistory(provider)
    memory = TargetMemory(tmp_path, provider)
    auto = AutomaticTargets(history, memory, [*PAIRS, "OTHER"])

    async def exercise():
        nonlocal now
        batches = await asyncio.gather(*(auto.forecast(s) for s in auto.symbols))
        assert len(batches) == 3
        for lower, close, upper in batches:
            assert lower["target"] < close["target"] == 100 < upper["target"]
            assert lower["forecast_at"] == close["forecast_at"] == upper["forecast_at"]
            assert close["forecast_method"] != "already_reached"
            assert close["touches"] == WEEK_BARS // 2
            assert close["validation"]["samples"] > 0
        recovered = AutomaticTargets(history, TargetMemory(tmp_path, provider), PAIRS)
        assert await recovered.forecast(PAIRS[0]) == []
        now += BAR
        await memory.settle()
        provider.target_extremes.assert_not_awaited()
        now += BAR
        await memory.settle()
        assert provider.target_extremes.await_count == 3
        for pair in (await recovered.snapshot())["pairs"]:
            assert pair["checks"] == 1
            assert [r["hit"] for r in pair["events"]] == [1, 0, 1]
        for s in PAIRS:
            second = await recovered.forecast(s)
            assert all(r["learning"]["samples"] == 1 for r in second)
            assert second[1]["forecast_at"] > batches[0][1]["expires_at"]
            provider.fetch_candles.assert_awaited_with(s, "5m", 2)

    asyncio.run(exercise())


def test_auto_refuses_wrong_feed_without_recording(tmp_path, monkeypatch):
    monkeypatch.setattr("project_invest.services.target_frequency.utc_now", lambda: NOW)
    provider = market(lambda: NOW)
    quote = asyncio.run(provider.fetch_quote(PAIRS[0]))
    provider.fetch_quote = AsyncMock(return_value=quote.model_copy(update={"source":"other"}))
    auto = AutomaticTargets(TargetHistory(provider), TargetMemory(tmp_path, provider), PAIRS)
    with pytest.raises(MarketDataProviderError):
        asyncio.run(auto.forecast(PAIRS[0]))
    assert not auto.memory.latest(PAIRS[0])
