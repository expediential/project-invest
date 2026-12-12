import asyncio
from datetime import date, datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from project_invest.api.atlas import install_atlas_routes
from project_invest.domain.instruments import HistoricalBar, NSECalendar
from project_invest.domain.models import ResearchJobStatus
from project_invest.providers.base import MarketDataProviderError
from project_invest.providers.binance import BinanceSpotProvider
from project_invest.services.job_queue import LocalResearchJobExecutor
from project_invest.services.market_atlas import IngestionSpec, MarketAtlas
from project_invest.storage.data_lake import LocalDataLake

START = 1735689600000  # 2025-01-01 00:00 UTC; synthetic fixtures, not evidence.


def dt(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc)


def row(index):
    opened = START + index * 3600000
    return [opened, "100", "110", "90", "105", "12", opened + 3599999]


async def no_sleep(_):
    pass


def provider_fixture(calls, gap=False):
    def respond(request):
        calls.append(request)
        if request.url.path.endswith("exchangeInfo"):
            symbol = request.url.params["symbol"]
            return httpx.Response(200, json={"symbols": [{"symbol": symbol, "baseAsset": symbol[:-4],
                "quoteAsset": "USDT", "isSpotTradingAllowed": True, "status": "TRADING", "filters": [
                    {"filterType": "PRICE_FILTER", "tickSize": "0.01"},
                    {"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"}]}]})
        start = int(request.url.params["startTime"])
        end = int(request.url.params["endTime"])
        selected = [row(i) for i in range(4) if start <= row(i)[0] <= end and not (gap and i == 1)]
        return httpx.Response(200, json=selected[:2])  # Force pagination.
    return BinanceSpotProvider(transport=httpx.MockTransport(respond), sleep=no_sleep)


@pytest.mark.parametrize("pair", ["BTC/USDT", "ETH/USDT", "SOL/USDT", "ADA/USDT"])
def test_paged_history_cache_and_fingerprint(tmp_path, pair):
    calls = []
    atlas = MarketAtlas(tmp_path, provider_fixture(calls))
    spec = IngestionSpec(pair=pair, start=dt(START), end=dt(START + 4 * 3600000)).model_dump(mode="json")
    first = asyncio.run(atlas.ingest(spec))
    count = len(calls)
    second = asyncio.run(atlas.ingest(spec))
    assert first == second
    assert len(calls) == count
    assert len(atlas.bars(f"BINANCE:SPOT:{pair}", "1h")) == 4
    snapshot = atlas.dataset(first.split(":")[1])
    assert snapshot["missing_open_times"] == []
    assert snapshot["instrument"]["quote_currency"] == "USDT"
    assert MarketAtlas(tmp_path).dataset(first.split(":")[1]) == snapshot


def test_missing_intervals_are_recorded(tmp_path):
    atlas = MarketAtlas(tmp_path, provider_fixture([], gap=True))
    ref = asyncio.run(atlas.ingest({"start": dt(START), "end": dt(START + 4 * 3600000)}))
    assert atlas.dataset(ref.split(":")[1])["missing_open_times"] == [dt(START + 3600000).isoformat()]


def test_empty_ingestion_does_not_publish_a_dataset(tmp_path):
    atlas = MarketAtlas(tmp_path, provider_fixture([]))
    with pytest.raises(ValueError, match="no completed history"):
        asyncio.run(atlas.ingest({"start": dt(START+4*3600000), "end": dt(START+5*3600000)}))
    assert atlas.datasets() == []


def test_incomplete_candles_rejected():
    provider = provider_fixture([])
    async def exercise():
        instrument = await provider.instrument("BTC/USDT")
        return await provider.history(instrument, "1h", dt(START), dt(START + 4 * 3600000), now=dt(START + 5400000))
    bars = asyncio.run(exercise())
    assert len(bars) == 1
    assert bars[0].available_at == dt(START + 3600000)


def test_duplicate_and_conflicting_candles():
    async def exercise(conflict):
        provider = provider_fixture([])
        instrument = await provider.instrument("BTC/USDT")
        duplicate = row(0)
        if conflict:
            duplicate[4] = "106"
        provider.transport = httpx.MockTransport(lambda request: httpx.Response(200, json=[row(0), duplicate]))
        return await provider.history(instrument, "1h", dt(START), dt(START + 3600000))
    assert len(asyncio.run(exercise(False))) == 1
    with pytest.raises(MarketDataProviderError, match="Conflicting"):
        asyncio.run(exercise(True))


def test_transient_failure_recovers():
    calls = []
    original = provider_fixture(calls)
    handler = original.transport.handler
    attempts = []
    def respond(request):
        attempts.append(request)
        return httpx.Response(503) if len(attempts) == 1 else handler(request)
    original.transport = httpx.MockTransport(respond)
    assert asyncio.run(original.instrument("BTC/USDT")).status == "TRADING"
    assert len(attempts) == 2


@pytest.mark.parametrize("status,retries", [(429, 3), (503, 3), (403, 1), (451, 1), (400, 1)])
def test_provider_errors_are_bounded(status, retries):
    calls = []
    def fail(request):
        calls.append(request)
        return httpx.Response(status, json={"msg": "unavailable"})
    provider = BinanceSpotProvider(httpx.MockTransport(fail), no_sleep)
    with pytest.raises(MarketDataProviderError):
        asyncio.run(provider.instrument("BTC/USDT"))
    assert len(calls) == retries


def test_calendars_fail_closed_for_unknown_year_and_handle_overrides():
    calendar = NSECalendar({date(2025, 1, 1)}, {2025}, {date(2025, 1, 3): None})
    assert calendar.session(date(2025, 1, 1)) is None
    assert calendar.session(date(2025, 1, 4)) is None
    assert calendar.session(date(2025, 1, 3)) is None
    opening, closing = calendar.session(date(2025, 1, 2))
    assert opening.hour == 3 and opening.minute == 45
    assert closing.hour == 10
    with pytest.raises(ValueError, match="coverage"):
        calendar.session(date(2026, 1, 2))


@pytest.mark.parametrize("changes", [{"pair": "../BTC"}, {"interval": "1M"}, {"start": "2025-01-01"},
    {"end": "2024-01-01T00:00:00Z"}, {"end": "2030-01-01T00:00:00Z"}, {"start": "2025-01-01T00:01:00Z"}])
def test_invalid_ingestion_is_rejected(changes):
    with pytest.raises(ValueError):
        IngestionSpec.model_validate({"start": dt(START), "end": dt(START + 3600000), **changes})


def test_invalid_prices_fail_validation():
    with pytest.raises(ValueError):
        HistoricalBar(open_time=dt(START), available_at=dt(START + 3600000),
                      open=100, high=90, low=80, close=105, volume=10)


def test_authenticated_submission_executes_without_research_or_orders(tmp_path):
    storage = LocalDataLake(tmp_path / "legacy")
    atlas = MarketAtlas(tmp_path / "atlas", provider_fixture([]))
    app = FastAPI()
    app.state.container = SimpleNamespace(storage=storage, settings=SimpleNamespace(research_interval="1d", trading_interval="5m"))
    app.state.resolved_symbols = ["TCS.NS"]
    app.state.market_atlas = atlas
    executor = LocalResearchJobExecutor(storage, object(), market_atlas=atlas)
    app.state.job_executor = executor
    def authorize(request: Request):
        if request.headers.get("Authorization") != "Bearer test":
            raise HTTPException(401, "Authentication required")
    install_atlas_routes(app, authorize)
    spec = {"start": dt(START).isoformat(), "end": dt(START + 4 * 3600000).isoformat()}
    with TestClient(app) as client:
        assert client.post("/api/atlas/ingest", json=spec).status_code == 401
        response = client.post("/api/atlas/ingest", json=spec, headers={"Authorization": "Bearer test"})
        assert response.status_code == 202
        assert atlas.instruments() == []  # HTTP handler did not contact provider.
        job = storage.claim_next_job(executor.worker_id)
        asyncio.run(executor._execute(job))
        finished = storage.get_job(job.job_id)
        assert finished.status == ResearchJobStatus.SUCCEEDED
        assert finished.result_reference.startswith("atlas-dataset:")
        data = client.get("/api/atlas/history", params={"instrument": "BINANCE:SPOT:BTC/USDT"}).json()
        assert len(data["bars"]) == 4 and data["state"] == "stale"
        assert any(x["instrument_id"] == "NSE:EQUITY:TCS.NS" for x in client.get("/api/atlas/instruments").json())
        assert client.get("/atlas").status_code == 200


def test_snapshot_requests_reject_misspelled_instrument_fields():
    from project_invest.api.experiments import EquitySnapshotRequest

    with pytest.raises(ValueError, match="extra_forbidden"):
        IngestionSpec(pairs="ETH/USDT", start=dt(START), end=dt(START + 3600000))
    with pytest.raises(ValueError, match="extra_forbidden"):
        EquitySnapshotRequest(symbol="TCS.NS", interval="1h", start=date(2025, 1, 1), end=date(2025, 1, 3))
