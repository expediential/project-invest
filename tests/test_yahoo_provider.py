from __future__ import annotations

from datetime import timedelta
import asyncio

import httpx
import pytest

from project_invest.providers.base import MarketDataIntegrityError, MarketDataProviderError
from project_invest.providers.yahoo import YahooFinanceProvider


def test_yahoo_history_window_expands_intraday_requests() -> None:
    provider = YahooFinanceProvider()

    history_15m = provider._history_window("15m", 365)
    history_1h = provider._history_window("1h", 365)
    history_1d = provider._history_window("1d", 365)

    assert history_15m >= timedelta(days=20)
    assert history_1h >= timedelta(days=80)
    assert history_1d >= timedelta(days=500)


def test_yahoo_intraday_history_window_is_bounded() -> None:
    provider = YahooFinanceProvider()

    history_1m = provider._history_window("1m", 5_000)
    history_5m = provider._history_window("5m", 5_000)

    assert history_1m <= timedelta(days=60)
    assert history_5m <= timedelta(days=60)


def test_history_checks_identity_and_preserves_reported_zero_volume(monkeypatch):
    provider = YahooFinanceProvider()
    result = {"meta": {"symbol": "TCS.NS"}, "timestamp": [100, 200],
              "indicators": {"quote": [{"open":[1,1], "high":[2,2], "low":[1,1],
                                        "close":[2,2], "volume":[None,0]}]}}

    async def payload(*args):
        return {"chart":{"result":[result]}}

    monkeypatch.setattr(provider, "_fetch_payload", payload)
    rows = asyncio.run(provider.fetch_candles("TCS.NS", "5m", 2))
    assert [(bar.timestamp.timestamp(),bar.volume) for bar in rows] == [(200,0)]
    result["meta"]["symbol"] = "OTHER"
    with pytest.raises(MarketDataIntegrityError, match="symbol mismatch"):
        asyncio.run(provider.fetch_candles("TCS.NS", "5m", 2))


@pytest.mark.parametrize("body", [b"<html>unavailable</html>", b"[]", b'{"chart":null}',
                                  b'{"chart":{"result":[{"meta":{"symbol":null}}]}}'])
def test_malformed_response_is_an_integrity_failure(monkeypatch, body):
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body)))
    monkeypatch.setattr("project_invest.providers.yahoo.httpx.AsyncClient", lambda **kwargs: client)
    with pytest.raises(MarketDataIntegrityError):
        asyncio.run(YahooFinanceProvider().fetch_candles("TCS.NS", "5m", 2))


@pytest.mark.parametrize(("field", "value"), [
    ("volume", []), ("volume", [False]), ("volume", [-1]), ("high", ["NaN"]), ("low", [12]),
])
def test_corrupt_candle_batch_does_not_update_session_state(monkeypatch, field, value):
    provider = YahooFinanceProvider()
    provider.market_states["ABC"] = "closed"
    columns = {"open": [10], "close": [10], "high": [11], "low": [9], "volume": [0], field: value}
    async def payload(*args):
        return {"chart": {"result": [{"meta": {"symbol": "ABC"}, "timestamp": [100],
                                     "indicators": {"quote": [columns]}}]}}
    monkeypatch.setattr(provider, "_fetch_payload", payload)
    with pytest.raises(MarketDataIntegrityError):
        asyncio.run(provider.fetch_candles("ABC", "5m", 1))
    assert provider.market_states["ABC"] == "closed"


@pytest.mark.parametrize("metadata", [
    {"currentTradingPeriod": []}, {"currentTradingPeriod": {"regular": {"start": 200, "end": 100}}},
    {"regularMarketPrice": True}, {"regularMarketTime": "invalid"},
])
def test_invalid_quote_metadata_is_reported_as_a_provider_error(monkeypatch, metadata):
    provider = YahooFinanceProvider()
    async def payload(*args):
        meta = {"symbol": "ABC", "regularMarketPrice": 10, "regularMarketTime": 100, "currency": "INR", **metadata}
        return {"chart": {"result": [{"meta": meta}]}}
    monkeypatch.setattr(provider, "_fetch_payload", payload)
    with pytest.raises(MarketDataIntegrityError):
        asyncio.run(provider.fetch_quote("ABC"))
    assert "ABC" not in provider.market_states


@pytest.mark.parametrize("codes", [(429, 200), (429, 429, 429), (404,)])
def test_quote_retries_only_rate_limits_and_reports_terminal_status(monkeypatch, codes):
    responses = iter(codes)
    delays = []

    async def sleep(delay):
        delays.append(delay)

    async def respond(_request):
        return httpx.Response(next(responses), json={"ok": True})

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr("project_invest.providers.yahoo.httpx.AsyncClient", lambda **kwargs: client)
    monkeypatch.setattr("project_invest.providers.yahoo.asyncio.sleep", sleep)
    call = YahooFinanceProvider()._fetch_payload("https://example.test/chart", {})
    if codes[-1] == 200:
        assert asyncio.run(call) == {"ok": True}
    else:
        with pytest.raises(MarketDataProviderError, match=f"status {codes[-1]}"):
            asyncio.run(call)
    assert delays == [1.25, 2.5][:len(codes)-1]
