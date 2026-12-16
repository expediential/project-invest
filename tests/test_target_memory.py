import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from project_invest.api.app import app
from project_invest.api.viewer import create_viewer
from project_invest.domain.instruments import HistoricalBar
from project_invest.providers.base import MarketDataProviderError
from project_invest.providers.binance import BinanceSpotProvider
from project_invest.services.target_memory import TargetMemory, calibrate

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
PAIR = "BTC/USDT"


def check(now, target=101, p=.4, symbol=PAIR, minutes=5):
    return {"symbol": symbol, "reference_at": now, "target": target, "reference_price": 100,
            "forecast_method": "volatility", "forecast_probability": p, "horizon_minutes": minutes}


def test_forward_check_survives_restart_and_retries_missing_prices(tmp_path, monkeypatch):
    now = START + SECOND * .25
    monkeypatch.setattr("project_invest.services.target_memory.utc_now", lambda: now)
    provider = SimpleNamespace(target_extremes=AsyncMock(side_effect=[MarketDataProviderError("gap"), (99.1, 101, 100)]))
    memory = TargetMemory(tmp_path, provider)
    above = memory.record(check(now))
    assert memory.record(check(now)) == above
    assert memory.record(check(now, 102))["learning"]["eligible"] is False
    below = memory.record(check(now, 99))
    assert below["learning"]["eligible"]
    assert above["forecast_at"] == START + SECOND
    assert above["expires_at"] == START + 301 * SECOND
    now = above["expires_at"] - SECOND
    memory = TargetMemory(tmp_path, provider)
    asyncio.run(memory.settle())
    provider.target_extremes.assert_not_awaited()
    now += SECOND * 4
    asyncio.run(memory.settle())
    assert memory.outcome(above["forecast_id"])["hit"] is None
    asyncio.run(memory.settle())
    assert provider.target_extremes.await_count == 1
    now += SECOND * 60
    asyncio.run(memory.settle())
    provider.target_extremes.assert_awaited_with(PAIR, above["forecast_at"], above["expires_at"])
    assert memory.outcome(above["forecast_id"])["hit"] is True
    assert memory.outcome(below["forecast_id"])["hit"] is False
    assert memory.record(check(now))["learning"]["samples"] == 1
    assert memory.record(check(now, symbol="SOL/USDT"))["learning"]["samples"] == 0
    assert memory.record(check(now, minutes=15))["learning"]["samples"] == 0


@pytest.mark.parametrize("reached", [True, False])
def test_learns_in_both_directions_after_forward_trial(tmp_path, monkeypatch, reached):
    now = START
    monkeypatch.setattr("project_invest.services.target_memory.utc_now", lambda: now)
    provider = SimpleNamespace(target_extremes=AsyncMock(return_value=(99, 102 if reached else 100, 100)))
    memory = TargetMemory(tmp_path, provider)

    async def forward():
        nonlocal now
        for i in range(30):
            d = memory.record(check(now))
            assert d["learning"]["samples"] == i
            assert d["learning"]["state"] == ("collecting" if i < 20 else "testing")
            assert d["forecast_probability"] == .4
            now += SECOND * 305
            await memory.settle()

    asyncio.run(forward())
    d = TargetMemory(tmp_path, provider).record(check(now))
    assert d["learning"]["state"] == "active"
    assert d["learning"]["candidate_brier"] < d["learning"]["base_brier"]
    delta = d["forecast_probability"] - .4
    assert 0 < (delta if reached else -delta) < .05
    assert d["forecast_probability"] + d["forecast_miss_probability"] == 1
    assert memory.record(check(now, 99))["learning"]["samples"] == 0


def test_worse_adjustments_never_override_the_base():
    rows = [{"base": .4, "candidate": .5, "hit": False}] * 30
    p, candidate, info = calibrate(.4, rows)
    assert p == .4 and candidate < p and info["state"] == "base_better"


def test_learning_replay_separates_directions_and_scores_before_learning():
    from scripts.replay_targets import WEEK_BARS, replay_five

    bars = [SimpleNamespace(open_time=START + timedelta(minutes=5*i), open=100, low=99,
                            high=101, close=100) for i in range(WEEK_BARS + 64)]
    scores = list(replay_five(bars, learning=True))
    assert len(scores) == 64
    assert all(predicted == base for _, predicted, base in scores[:60])
    assert all(predicted < base for _, predicted, base in scores[60:])


def test_window_never_starts_before_either_clock(tmp_path, monkeypatch):
    now = START + SECOND * .8
    monkeypatch.setattr("project_invest.services.target_memory.utc_now", lambda: now)
    memory = TargetMemory(tmp_path, None)
    assert memory.record(check(START), -.9)["forecast_at"] == START + SECOND
    assert memory.record(check(now, 102), .5)["forecast_at"] == START + SECOND * 2
    with pytest.raises(MarketDataProviderError):
        memory.record(check(START - 16 * SECOND))


def test_binance_settlement_excludes_empty_seconds_and_rejects_gaps():
    provider = BinanceSpotProvider()
    provider._verified_instrument = AsyncMock(return_value=SimpleNamespace(native_symbol="BTCUSDT"))
    provider.verified_market_time = AsyncMock(return_value=START.timestamp() + 3)
    bars = [HistoricalBar(open_time=START+i*SECOND, available_at=START+(i+1)*SECOND, open=100,
                          low=99 if i else 80, high=101 if i else 120, close=100, volume=i) for i in range(3)]
    provider.history = AsyncMock(return_value=bars)
    end = START + 3 * SECOND
    assert asyncio.run(provider.target_extremes(PAIR, START, end)) == (99, 101, 100)
    for invalid in (bars[1:], bars[:2], [bars[0], bars[2]], bars + [bars[-1]],
                    [b.model_copy(update={"volume":0}) for b in bars]):
        provider.history.return_value = invalid
        with pytest.raises(MarketDataProviderError):
            asyncio.run(provider.target_extremes(PAIR, START, end))
    with pytest.raises(MarketDataProviderError):
        asyncio.run(provider.target_extremes(PAIR, START, end + SECOND))


def test_result_lookup_by_id_on_host_and_phone(tmp_path, monkeypatch):
    memory = TargetMemory(tmp_path, None)
    monkeypatch.setattr("project_invest.services.target_memory.utc_now", lambda: START)
    key = memory.record(check(START))["forecast_id"]
    monkeypatch.setattr(app.state, "target_memory", memory, raising=False)
    monkeypatch.setattr(app.state, "container", SimpleNamespace(
        settings=SimpleNamespace(remote_auth_required=False, market_data_provider="binance", execution_mode="paper")),
        raising=False)
    path = "/api/market/target-result"
    host = TestClient(app)
    response = host.get(path, params={"forecast_id": key})
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["hit"] is None
    upstream = httpx.AsyncClient(base_url="http://localhost", transport=httpx.ASGITransport(app=app))
    try:
        with TestClient(create_viewer(upstream, "test")) as client:
            assert client.get(path, params={"forecast_id":key}).status_code == 401
            client.auth = ("viewer", "test")
            assert client.get(path, params={"forecast_id":"bad"}).status_code == 422
            assert client.get(path, params={"forecast_id":key}).json() == response.json()
            assert client.get(path, params={"forecast_id":"0"*32}).status_code == 404
    finally:
        asyncio.run(upstream.aclose())
