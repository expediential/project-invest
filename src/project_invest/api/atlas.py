from datetime import datetime, timezone

from fastapi import HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from project_invest.api.research_ui import research_page
from project_invest.domain.instruments import Instrument, RESOLUTIONS
from project_invest.domain.models import ResearchJob
from project_invest.services.market_atlas import IngestionSpec


def install_atlas_routes(app, require_access, page_response=None):
    @app.get("/atlas", response_class=HTMLResponse)
    def atlas_page(request: Request):
        return page_response(request, PAGE) if page_response else PAGE

    @app.get("/api/atlas/instruments")
    def instruments(request: Request):
        container = request.app.state.container
        crypto = request.app.state.market_atlas.instruments()
        existing = {item.instrument_id for item in crypto}
        for pair in ("BTC/USDT", "ETH/USDT", "SOL/USDT"):
            identity = f"BINANCE:SPOT:{pair}"
            if identity not in existing:
                crypto.append(Instrument(instrument_id=identity, asset_class="crypto_spot", venue="BINANCE",
                    native_symbol=pair.replace("/", ""), base_currency=pair.split("/")[0], quote_currency="USDT",
                    calendar="24/7", timezone="UTC", provider="binance_public_spot"))
        equities = [Instrument(instrument_id=f"NSE:EQUITY:{symbol}", asset_class="equity", venue="NSE",
                    native_symbol=symbol, base_currency=symbol.removesuffix(".NS"), quote_currency="INR",
                    calendar="NSE (holiday schedule unconfigured)", timezone="Asia/Kolkata", provider="yahoo",
                    resolutions=[container.settings.research_interval, container.settings.trading_interval])
                    for symbol in request.app.state.resolved_symbols if symbol.endswith(".NS")]
        return crypto + equities

    @app.get("/api/atlas/history")
    def history(request: Request, instrument: str, interval: str = "1h", limit: int = Query(1000, ge=1, le=10000)):
        if interval not in RESOLUTIONS:
            raise HTTPException(422, "Unsupported interval")
        atlas = request.app.state.market_atlas
        if instrument.startswith("NSE:EQUITY:"):
            symbol = instrument.removeprefix("NSE:EQUITY:")
            rows = request.app.state.container.storage.load_candles(symbol, interval, stage="processed")[-limit:]
            return {"instrument": instrument, "quote_currency": "INR", "state": "historical" if rows else "unavailable",
                    "bars": [{**row.model_dump(mode="json"), "open_time": row.timestamp.isoformat(), "available_at": None} for row in rows],
                    "warning": "Legacy equity data: session completion and holiday coverage are not certified. Excluded from cross-market studies."}
        bars = atlas.bars(instrument, interval, limit)
        latest = bars[-1].available_at if bars else None
        gaps = sum(max(0, int((b.open_time - a.open_time).total_seconds()) // RESOLUTIONS[interval] - 1)
                   for a, b in zip(bars, bars[1:]))
        return {"instrument": instrument, "state": "unavailable" if latest is None else
                ("stale" if (datetime.now(timezone.utc) - latest).total_seconds() > 2 * RESOLUTIONS[interval] else "fresh"),
                "bars": bars, "missing_intervals_between_bars": gaps,
                "warning": "Completed historical spot candles; freshness is not a live quote. Values remain in their native quote currency."}

    @app.get("/api/atlas/datasets/{fingerprint}")
    def dataset(request: Request, fingerprint: str):
        result = request.app.state.market_atlas.dataset(fingerprint)
        if result is None:
            raise HTTPException(404, "Dataset not found")
        return {"fingerprint": fingerprint, **result}

    @app.post("/api/atlas/ingest", status_code=202)
    def ingest(payload: IngestionSpec, request: Request):
        require_access(request)
        if request.app.state.job_executor is None:
            raise HTTPException(503, "Local job executor is disabled")
        job = ResearchJob(job_type="crypto_ingestion", purpose=f"Spot history: {payload.pair}",
                          experiment_config=payload.model_dump(mode="json"))
        request.app.state.container.storage.create_job(job)
        return job


PAGE = research_page("atlas")
