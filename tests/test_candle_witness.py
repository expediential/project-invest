import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from project_invest.domain.candle_witness import CHILD_INTERVALS
from project_invest.domain.instruments import RESOLUTIONS
from project_invest.config import Settings
from project_invest.container import build_container
from project_invest.domain.models import StrategyGenome, TradeSignal
from project_invest.providers.base import MarketDataProviderError
from project_invest.providers.binance import BinanceSpotProvider
from project_invest.services.decision_evidence import DecisionEvidence
from project_invest.services.ingestion import MarketDataIngestionService
from project_invest.services.strategy_signals import StrategySignalEngine
from project_invest.storage.data_lake import LocalDataLake


PAIR = "BTC/USDT"


def fixture_feed(interval, fault=None):
    def respond(request):
        params = request.url.params
        if request.url.path.endswith("/time"):
            return httpx.Response(200, json={"serverTime": int(datetime.now(timezone.utc).timestamp()*1000)})
        assert params["symbol"] == "BTCUSDT"
        if request.url.path.endswith("exchangeInfo"):
            return httpx.Response(200, json={"symbols": [{
                "symbol": "BTCUSDT", "baseAsset": "BTC", "quoteAsset": "USDT",
                "status": "TRADING", "isSpotTradingAllowed": True, "filters": [
                    {"filterType": "PRICE_FILTER", "tickSize": ".01"},
                    {"filterType": "LOT_SIZE", "stepSize": ".00001", "minQty": ".00001"}]}]})
        opening = int(params["startTime"])
        stop = int(params["endTime"]) + 1
        period = RESOLUTIONS[params["interval"]] * 1000
        parent = params["interval"] == interval
        count = RESOLUTIONS[interval] // RESOLUTIONS[CHILD_INTERVALS[interval]]
        data = [[t, "100", "102", "99", "101", str(count) if parent else "1", t + period - 1]
                for t in range(opening, stop, period)]
        if not parent:
            if fault == "gap":
                data.pop(1)
            elif fault == "wrong volume":
                data[0][5] = "1.01"
            elif fault == "wrong high":
                data[-1][2] = "105"
            elif fault == "nonfinite":
                data[0][2] = "Infinity"
            elif fault == "outage":
                return httpx.Response(503)
        return httpx.Response(200, json=data)
    return BinanceSpotProvider(httpx.MockTransport(respond), lambda _: asyncio.sleep(0))


def test_year_cache_reuses_only_complete_blocks_and_refetches_corruption(tmp_path, monkeypatch):
    from project_invest.providers.spot_history import BLOCK, STEP

    feed = fixture_feed("15m")
    feed.history_root = tmp_path
    width = int(STEP.total_seconds()) * BLOCK
    end = (int(datetime.now(timezone.utc).timestamp()) // width - 1) * width
    calls = []
    original = feed.history

    async def clock():
        return end

    async def count(instrument, interval, start, stop):
        calls.append((interval, start, stop))
        return await original(instrument, interval, start, stop)

    monkeypatch.setattr(feed, "verified_market_time", clock)
    monkeypatch.setattr(feed, "history", count)
    size = BLOCK * 2 + 1
    first = asyncio.run(feed.fetch_candles(PAIR, "15m", size))
    assert len(first) == size and first[-1].witness
    assert [x[0] for x in calls] == ["15m", "15m", "15m", "5m"]
    assert len(list(tmp_path.glob("*.bars"))) == 2
    calls.clear()
    assert asyncio.run(feed.fetch_candles(PAIR, "15m", size)) == first
    assert [x[0] for x in calls] == ["15m", "5m"]
    next(tmp_path.glob("*.bars")).write_bytes(b"damaged")
    calls.clear()
    assert asyncio.run(feed.fetch_candles(PAIR, "15m", size)) == first
    assert [x[0] for x in calls] == ["15m", "15m", "5m"]
    end += int(STEP.total_seconds())
    advanced = asyncio.run(feed.fetch_candles(PAIR, "15m", size))
    assert advanced[0].timestamp == first[1].timestamp
    assert advanced[-1].timestamp == first[-1].timestamp + STEP


def test_missing_leading_bar_is_not_saved_or_silently_shortened(tmp_path, monkeypatch):
    feed = fixture_feed("15m")
    feed.history_root = tmp_path
    original = feed.history

    async def incomplete(*args):
        return (await original(*args))[1:]

    monkeypatch.setattr(feed, "history", incomplete)
    with pytest.raises(MarketDataProviderError, match="incomplete 15m"):
        asyncio.run(feed.fetch_candles(PAIR, "15m", 2500))
    assert not list(tmp_path.iterdir())


def test_verified_cache_rechecks_market_time_before_reuse(tmp_path, monkeypatch):
    provider = fixture_feed("15m")
    service = MarketDataIngestionService(provider, LocalDataLake(tmp_path))
    async def scenario():
        await service.ingest_symbol(PAIR, "15m", 4)
        async def unavailable():
            raise MarketDataProviderError("Clock sample unavailable")
        monkeypatch.setattr(provider, "verified_market_time", unavailable)
        with pytest.raises(MarketDataProviderError, match="Clock sample unavailable"):
            await service.ingest_symbol(PAIR, "15m", 4)
        assert service.last_fetch_errors[(PAIR, "15m")] == "Clock sample unavailable"
    asyncio.run(scenario())


def test_exchange_clock_skew_blocks_candle_reads_and_recovers(monkeypatch):
    provider = fixture_feed("15m")
    clock = [100.]
    offset = [2500]
    probes = []
    original = provider._get

    async def get(client, path, params, *, timed=False):
        if path.endswith("/time"):
            probes.append(path)
            assert timed
            data = {"serverTime": int((datetime.now(timezone.utc).timestamp() + offset[0]) * 1000)}
            return data, clock[0], clock[0]
        return await original(client, path, params)

    monkeypatch.setattr("project_invest.providers.binance.monotonic", lambda: clock[0])
    monkeypatch.setattr(provider, "_get", get)
    async def run():
        for _ in range(2):
            with pytest.raises(MarketDataProviderError, match="Sync the host clock"):
                await provider.fetch_candles(PAIR, "15m", 4)
        assert len(probes) == 1
        clock[0] += 61
        offset[0] = 0
        rows = await provider.fetch_candles(PAIR, "15m", 4)
        assert rows[-1].witness and len(probes) == 2
    asyncio.run(run())


@pytest.mark.parametrize("interval,count", [("15m", 3), ("1h", 4)])
def test_witness_survives_storage_and_replays_offline(tmp_path, interval, count):
    lake = LocalDataLake(tmp_path)
    service = MarketDataIngestionService(fixture_feed(interval), lake)
    _, bars = asyncio.run(service.ingest_symbol(PAIR, interval, 100))
    last = bars[-1]
    assert len(last.witness.observations) == count
    assert lake.load_candles(PAIR, interval, "processed")[-1] == last
    # Changing a local copy or cache file cannot inherit this worker's verified result.
    saved = last.model_copy(deep=True)
    last.close += .5
    lake.store_candles(PAIR, interval, bars, "processed")
    source, bars = asyncio.run(service.ingest_symbol(PAIR, interval, 100))
    assert source == "cache" and bars[-1] == saved
    now = saved.timestamp + timedelta(seconds=RESOLUTIONS[interval])
    signal = TradeSignal(symbol=PAIR, timestamp=now, action="HOLD", confidence=0, reason="fixture",
                         strategy_id="test", candle_witness=saved.witness)
    ledger = DecisionEvidence(tmp_path / "evidence")
    engine = StrategySignalEngine()
    identity = ledger.capture(PAIR, interval, bars, "sideways", signal, False, engine, now=now)
    replay = ledger.replay(identity, engine)
    assert replay["matched"] and replay["verified_candle_witness"] == saved.witness.digest
    altered = saved.model_copy(deep=True)
    altered.witness.digest = "0"*64
    other = DecisionEvidence(tmp_path / "altered")
    identity = other.capture(PAIR, interval, [*bars[:-1], altered], "sideways", signal, False, engine, now=now)
    with pytest.raises(ValueError, match="digest mismatch"):
        other.replay(identity, engine)


@pytest.mark.parametrize("fault", ["gap", "wrong volume", "wrong high", "nonfinite", "outage"])
def test_bad_witness_cannot_fall_back_to_fresh_disk_cache(tmp_path, fault):
    lake = LocalDataLake(tmp_path)
    good = MarketDataIngestionService(fixture_feed("15m"), lake)
    _, original = asyncio.run(good.ingest_symbol(PAIR, "15m", 4))
    restarted = MarketDataIngestionService(fixture_feed("15m", fault), lake)
    with pytest.raises(MarketDataProviderError):
        asyncio.run(restarted.ingest_symbol(PAIR, "15m", 4))
    assert restarted.last_fetch_errors[(PAIR, "15m")]
    assert lake.load_candles(PAIR, "15m", "processed") == original


def test_paper_worker_persists_witness_and_skips_an_unverifiable_exit(tmp_path):
    config = Settings(_env_file=None, environment="test", data_root=tmp_path, market_data_provider="binance",
                      base_currency="USDT", allow_mock_data=False, use_market_universes=False,
                      execution_markets=["CRYPTO"], research_symbols=[PAIR], trading_interval="15m",
                      paper_quantity_step=.000001, starting_capital=10000)
    container = build_container(config)
    lab = container.trading_lab
    try:
        genome = StrategyGenome(strategy_id="fixture-entry", stop_loss_pct=.02)
        initial = TradeSignal(symbol=PAIR, action="BUY", reason="Fixture position", confidence=.8,
                              strategy_id=genome.strategy_id)
        assert container.execution_engine.execute(initial, 130, genome).status.value == "FILLED"
        lab.ingestion.primary_provider = fixture_feed("15m", "wrong volume")
        with pytest.raises(MarketDataProviderError, match="OHLCV"):
            asyncio.run(lab.run_cycle([PAIR]))
        assert len(container.storage.load_trades()) == 1
        lab.ingestion.primary_provider = fixture_feed("15m")
        report = asyncio.run(lab.run_cycle([PAIR]))
        order = report.results[0].latest_order
        assert order.status.value == "FILLED" and order.action.value == "SELL"
        assert order.requested_price == 101 and order.candle_witness.child_interval == "5m"
        assert container.storage.load_trades()[-1].candle_witness == order.candle_witness
    finally:
        container.close()
