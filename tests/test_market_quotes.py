import asyncio
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest

from project_invest.domain.models import Candle, StrategyFamily, StrategyGenome, SignalAction, utc_now
from project_invest.providers.binance import BinanceSpotProvider
from project_invest.providers.yahoo import YahooFinanceProvider
from project_invest.services.market_quotes import MarketQuote, MarketQuoteFeed
from project_invest.services.strategy_signals import StrategySignalEngine


def quote(**changes):
    return MarketQuote(**{"symbol": "ABC", "price": 100, "currency": "USD", "source": "test",
                         "observed_at": utc_now(), "market_state": "open", "note": "fixture", **changes})


def test_feed_keeps_last_price_but_marks_errors_and_recovers():
    async def scenario():
        current = quote()
        fail = False
        async def fetch(symbol):
            if fail:
                raise RuntimeError("connection failed")
            return current
        feed = MarketQuoteFeed(SimpleNamespace(fetch_quote=fetch), ["ABC"])
        await feed.refresh()
        assert feed.snapshot()["quotes"][0]["state"] == "fresh"
        fail = True
        await feed.refresh()
        row = feed.snapshot()["quotes"][0]
        assert row["state"] == "disconnected" and row["price"] == 100
        assert row["observed_at"] == current.observed_at.isoformat().replace('+00:00', 'Z')
        fail = False
        current = quote(price=101)
        await feed.refresh()
        row = feed.snapshot()["quotes"][0]
        assert row["state"] == "fresh" and row["price"] == 101 and row["error"] is None
    asyncio.run(scenario())


@pytest.mark.parametrize("changes,state", [
    ({"observed_at": utc_now()-timedelta(minutes=10)}, "delayed"),
    ({"observed_at": utc_now()-timedelta(days=1), "market_state": "closed"}, "closed"),
    ({"received_at": utc_now()-timedelta(minutes=2)}, "disconnected"),
])
def test_quote_age_and_market_session_are_not_disguised(changes, state):
    feed = MarketQuoteFeed(None, ["ABC"])
    feed.quotes["ABC"] = quote(**changes)
    assert feed.snapshot()["quotes"][0]["state"] == state


def test_feed_bounds_requests_rejects_regression_and_stops():
    async def scenario():
        current = quote()
        calls = 0
        async def fetch(symbol):
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.01)
            return current
        feed = MarketQuoteFeed(SimpleNamespace(fetch_quote=fetch), ["ABC", "ABC", "DEF"], max_symbols=1)
        await asyncio.gather(feed.refresh(), feed.refresh())
        assert calls == 1 and feed.snapshot()["omitted_symbols"] == 1
        current = quote(observed_at=utc_now()-timedelta(days=1))
        await feed.refresh()
        assert "backwards" in feed.snapshot()["quotes"][0]["error"]
        current = quote(observed_at=utc_now()+timedelta(days=1))
        await feed.refresh()
        assert "future" in feed.snapshot()["quotes"][0]["error"]
        await feed.start()
        await feed.stop()
        assert feed._task is None
    asyncio.run(scenario())


def test_yahoo_quote_uses_provider_timestamp_and_regular_session(monkeypatch):
    provider = YahooFinanceProvider()
    now = utc_now()
    async def payload(url, params):
        return {"chart": {"result": [{"meta": {"symbol": "ABC", "currency": "INR",
            "regularMarketPrice": 123.45, "regularMarketTime": int(now.timestamp())-30,
            "currentTradingPeriod": {"regular": {"start": now.timestamp()-3600, "end": now.timestamp()+3600}}}}]}}
    monkeypatch.setattr(provider, "_fetch_payload", payload)
    result = asyncio.run(provider.fetch_quote("ABC"))
    assert result.price == 123.45 and result.market_state == "open"
    assert result.observed_at.timestamp() == int(now.timestamp())-30
    assert result.currency == "INR"
    assert provider._history_window("1m", 10000) <= timedelta(days=7)


def test_binance_quote_uses_latest_trade_time_without_api_key():
    now = utc_now()
    def handle(request):
        assert request.url.path == "/api/v3/aggTrades"
        assert request.url.params["symbol"] == "BTCUSDT"
        assert "x-mbx-apikey" not in request.headers
        return httpx.Response(200, json=[{"p": "100.25", "T": int(now.timestamp()*1000)}])
    provider = BinanceSpotProvider(transport=httpx.MockTransport(handle))
    provider._instruments["BTC/USDT"] = SimpleNamespace(native_symbol="BTCUSDT", quote_currency="USDT", status="TRADING")
    result = asyncio.run(provider.fetch_quote("BTC/USDT"))
    assert result.price == 100.25 and abs((result.observed_at-now).total_seconds()) < .001


def test_donchian_uses_prior_highs_and_lows_and_flat_rsi_is_neutral():
    engine = StrategySignalEngine()
    genome = StrategyGenome(family=StrategyFamily.DONCHIAN, short_window=10, long_window=20)
    def bars(close):
        now = utc_now()
        rows = [Candle(symbol="ABC", timestamp=now-timedelta(minutes=30-i), open=100, high=105, low=95, close=100) for i in range(21)]
        rows[-1] = rows[-1].model_copy(update={"close": close, "high": max(close,105), "low": min(close,95)})
        return rows
    assert engine.generate_signal(genome, bars(106)).action == SignalAction.BUY
    assert engine.generate_signal(genome, bars(104)).action == SignalAction.HOLD
    assert engine.generate_signal(genome, bars(94), has_position=True).action == SignalAction.SELL
    assert engine.library._rsi([100]*30,14) == 50
    assert engine.library._rsi(list(range(30,0,-1)),14) == 0


def test_mock_cannot_masquerade_as_live_quote():
    feed = MarketQuoteFeed(None, ["ABC"])
    asyncio.run(feed.refresh())
    row = feed.snapshot()["quotes"][0]
    assert row["price"] is None and row["state"] == "unavailable"
    assert "not a live feed" in row["error"]
