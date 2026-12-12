import asyncio
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from project_invest.domain.models import Candle, FeatureRow, StrategyFamily, StrategyGenome, StrategyRegistryEntry, SignalAction, utc_now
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


def test_binance_quote_uses_latest_trade_time_without_api_key(monkeypatch):
    now = utc_now()
    def handle(request):
        assert request.url.path == "/api/v3/aggTrades"
        assert request.url.params["symbol"] == "BTCUSDT"
        assert "x-mbx-apikey" not in request.headers
        return httpx.Response(200, json=[{"a": 901, "p": "100.25", "T": int(now.timestamp()*1000)}])
    provider = BinanceSpotProvider(transport=httpx.MockTransport(handle))
    async def instrument(_):
        return SimpleNamespace(native_symbol="BTCUSDT", quote_currency="USDT", status="TRADING")
    monkeypatch.setattr(provider, "instrument", instrument)
    result = asyncio.run(provider.fetch_quote("BTC/USDT"))
    assert result.price == 100.25 and abs((result.observed_at-now).total_seconds()) < .001
    assert result.aggregate_trade_id == 901


def test_binance_rechecks_market_status_before_returning_more_candles(monkeypatch):
    from project_invest.providers.base import MarketDataProviderError
    clock = [10.]
    calls = []
    provider = BinanceSpotProvider()
    monkeypatch.setattr("project_invest.providers.binance.monotonic", lambda: clock[0])

    async def instrument(symbol):
        calls.append(symbol)
        await asyncio.sleep(0)
        return SimpleNamespace(status="TRADING" if len(calls) == 1 else "HALT")
    monkeypatch.setattr(provider, "instrument", instrument)

    async def check():
        pair = "BTC/USDT"
        first, second = await asyncio.gather(provider._verified_instrument(pair), provider._verified_instrument(pair))
        assert first is second and calls == [pair]
        clock[0] += provider.instrument_ttl_seconds
        with pytest.raises(MarketDataProviderError, match="not trading"):
            await provider.fetch_candles(pair, "5m", 2)
        assert calls == [pair, pair]
    asyncio.run(check())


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


def test_sampled_chart_uses_market_time_and_bounds_memory():
    feed = MarketQuoteFeed(None, ["ABC"])
    base = utc_now().replace(microsecond=0) - timedelta(minutes=6)
    for i in range(351):
        feed._record("ABC", quote(price=100+i, observed_at=base+timedelta(seconds=i)))
    feed._record("ABC", quote(price=455, observed_at=base+timedelta(seconds=350, milliseconds=50)))
    points = feed.snapshot()["quotes"][0]["history"]
    assert len(points) == 301 and points[0][1] == 150 and points[-1][1] == 455
    assert points[-1][0] == int(base.timestamp()*1000)+350050


def test_live_stream_recovers_to_polling_and_rejects_late_poll_response():
    async def scenario():
        now = utc_now()
        started, release = asyncio.Event(), asyncio.Event()
        async def fetch(symbol):
            started.set()
            await release.wait()
            return quote(price=99, observed_at=now-timedelta(seconds=1))
        feed = MarketQuoteFeed(SimpleNamespace(fetch_quote=fetch), ["ABC"])
        polling = asyncio.create_task(feed.refresh())
        await started.wait()
        feed._record("ABC", quote(price=105, observed_at=now, transport="stream"))
        release.set()
        await polling
        row = feed.snapshot()["quotes"][0]
        assert row["price"] == 105 and row["transport"] == "stream" and row["error"] is None
        feed.quotes["ABC"] = feed.quotes["ABC"].model_copy(update={"received_at": now-timedelta(minutes=1)})
        async def recovered(symbol):
            return quote(price=106, observed_at=now+timedelta(milliseconds=1))
        feed.provider.fetch_quote = recovered
        await feed.refresh()
        assert feed.quotes["ABC"].price == 106 and feed.quotes["ABC"].transport == "poll"
    asyncio.run(scenario())


def test_delayed_stream_event_does_not_suppress_polling():
    async def scenario():
        async def fetch(symbol):
            return quote(price=106)
        feed = MarketQuoteFeed(SimpleNamespace(fetch_quote=fetch), iter(["ABC", "DEF"]), max_symbols=1)
        feed.stream_status = "receiving"
        feed._record("ABC", quote(transport="stream", observed_at=utc_now()-timedelta(minutes=3)))
        await feed.refresh()
        result = feed.snapshot()
        assert result["omitted_symbols"] == 1
        assert result["quotes"][0]["transport"] == "poll" and result["quotes"][0]["state"] == "fresh"
    asyncio.run(scenario())


@pytest.mark.parametrize("poll_id,winning_transport", [(10, "stream"), (11, "stream"), (12, "poll")])
def test_same_millisecond_poll_stream_race_uses_exchange_id(poll_id, winning_transport):
    async def scenario():
        observed = utc_now()
        started, release = asyncio.Event(), asyncio.Event()

        async def fetch(_symbol):
            started.set()
            await release.wait()
            return quote(price=poll_id, aggregate_trade_id=poll_id, observed_at=observed)

        feed = MarketQuoteFeed(SimpleNamespace(fetch_quote=fetch), ["ABC"])
        polling = asyncio.create_task(feed.refresh())
        await started.wait()
        feed._record("ABC", quote(price=11, aggregate_trade_id=11, observed_at=observed, transport="stream"))
        release.set()
        await polling
        feed._record("ABC", quote(price=9, aggregate_trade_id=9, observed_at=observed, transport="stream"), ignore_older=True)
        row = feed.snapshot()["quotes"][0]
        assert row["price"] == row["aggregate_trade_id"] == max(11, poll_id)
        assert row["transport"] == winning_transport and row["error"] is None
        assert len(row["history"]) == 1
        with pytest.raises(ValueError, match="Conflicting"):
            feed._record("ABC", quote(price=800, aggregate_trade_id=row["aggregate_trade_id"], observed_at=observed))
        assert feed.quotes["ABC"].price == row["price"]
    asyncio.run(scenario())


def test_dashboard_symbol_routes_read_stored_stock_and_crypto_data(tmp_path, monkeypatch):
    from project_invest.api.app import app
    from project_invest.storage.data_lake import LocalDataLake

    storage = LocalDataLake(tmp_path)
    settings = SimpleNamespace(remote_auth_required=False)
    monkeypatch.setattr(app.state, "container", SimpleNamespace(storage=storage, settings=settings), raising=False)
    client = TestClient(app)
    for symbol, price in [("BTC/USDT", 105.0), ("ABC.NS", 200.0)]:
        now = utc_now()
        storage.store_candles(symbol, "1m", [Candle(symbol=symbol, timestamp=now, open=price, high=price, low=price, close=price)], stage="processed")
        storage.store_features(symbol, "1m", [FeatureRow(symbol=symbol, timestamp=now, close=price)])
        storage.save_strategy_registry(symbol, [StrategyRegistryEntry(symbol=symbol, genome=StrategyGenome(strategy_id="route-test"))])
        for endpoint in ["market", "features", "strategies"]:
            for segment in {symbol, symbol.replace("/", "%2F")}:
                response = client.get(f"/api/{endpoint}/{segment}?interval=1m")
                assert response.status_code == 200
                assert [item["symbol"] for item in response.json()] == [symbol]
    assert "algorithms" in client.get("/api/strategies/catalog").json()


def test_currency_change_cannot_mix_price_units_in_history():
    feed = MarketQuoteFeed(None, ["ABC"])
    first = quote(currency="USD")
    feed._record("ABC", first)
    feed._record("ABC", quote(currency="EUR", observed_at=first.observed_at + timedelta(seconds=1)))
    assert len(feed.history["ABC"]) == 1


def test_trade_sequence_identifiers_cannot_be_coerced():
    for malformed in (True, 2.0, "2", -1):
        with pytest.raises(ValueError):
            quote(aggregate_trade_id=malformed)
    assert quote(aggregate_trade_id=0).aggregate_trade_id == 0
