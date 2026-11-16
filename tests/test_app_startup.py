from __future__ import annotations

from types import SimpleNamespace
from contextlib import nullcontext

from fastapi.testclient import TestClient

import project_invest.api.app as app_module
from project_invest.config import Settings
from project_invest.domain.models import ResearchJob, ResearchJobStatus, utc_now


class _DummyStorage:
    backend_name = "local"

    def exclusive_operation(self, name):
        return nullcontext()

    def __init__(self) -> None:
        self.candle_reads = 0
        self.jobs: list[ResearchJob] = []

    def load_latest_report(self, stream: str = "research"):
        return None

    def load_portfolio(self):
        return None

    def load_portfolio_history(self, limit: int = 2_000):
        return []

    def load_candles(self, symbol: str, interval: str, stage: str = "processed"):
        self.candle_reads += 1
        assert stage == "processed"
        return []

    def create_job(self, job: ResearchJob) -> None:
        self.jobs.append(job)

    def list_jobs(self, limit: int | None = None) -> list[ResearchJob]:
        return self.jobs if limit is None else self.jobs[-limit:]

    def get_job(self, job_id: str) -> ResearchJob | None:
        return next((job for job in self.jobs if job.job_id == job_id), None)

    def update_job(self, job: ResearchJob) -> None:
        for index, item in enumerate(self.jobs):
            if item.job_id == job.job_id:
                self.jobs[index] = job
                return
        raise KeyError(job.job_id)

    def claim_next_job(self, worker_id: str) -> ResearchJob | None:
        for job in self.jobs:
            if job.status == ResearchJobStatus.QUEUED:
                job.status = ResearchJobStatus.RUNNING
                job.claimed_by = worker_id
                job.started_at = utc_now()
                job.heartbeat_at = job.started_at
                return job
        return None

    def close(self) -> None:
        return None


def test_health_endpoint_uses_the_standalone_worker_topology(monkeypatch) -> None:
    dummy_settings = Settings(
        research_symbols="RELIANCE.NS,TCS.NS",
        use_market_universes=False,
        market_universes="NSE",
        api_auth_token="test-token",
    )
    dummy_container = SimpleNamespace(
        settings=dummy_settings,
        storage=_DummyStorage(),
        research_lab=object(),
        trading_lab=object(),
        close=lambda: None,
    )

    monkeypatch.setattr(app_module, "build_container", lambda _: dummy_container)

    with TestClient(app_module.app) as client:
        response = client.get("/health")

    payload = response.json()
    assert response.status_code == 200
    assert payload["status"] == "ok"
    assert payload["embedded_loops_enabled"] is False
    assert payload["worker_launch_mode"] == "standalone"
    assert payload["worker_running"] is False


def test_health_endpoint_shows_api_only_launch_hint_when_workers_are_not_running(monkeypatch) -> None:
    dummy_settings = Settings(
        research_symbols="RELIANCE.NS,TCS.NS",
        use_market_universes=False,
        market_universes="NSE",
        research_loop_enabled=False,
        trading_loop_enabled=False,
        live_loop_enabled=False,
    )
    dummy_container = SimpleNamespace(
        settings=dummy_settings,
        storage=_DummyStorage(),
        research_lab=object(),
        trading_lab=object(),
        close=lambda: None,
    )

    monkeypatch.setattr(app_module, "build_container", lambda _: dummy_container)

    with TestClient(app_module.app) as client:
        response = client.get("/health")

    payload = response.json()
    assert response.status_code == 200
    assert payload["worker_launch_mode"] == "standalone"
    assert payload["worker_running"] is False
    assert "run-project-invest.cmd" in payload["launch_hint"]


def test_run_trading_returns_detail_when_cycle_fails(monkeypatch) -> None:
    dummy_settings = Settings(
        research_symbols="RELIANCE.NS,TCS.NS",
        use_market_universes=False,
        market_universes="NSE",
        api_auth_token="test-token",
    )

    async def failing_trade_cycle(symbols=None):
        raise RuntimeError("kaboom")

    async def ok_research_cycle(symbols=None, execute_trades=False):
        return {"ok": True}

    dummy_container = SimpleNamespace(
        settings=dummy_settings,
        storage=_DummyStorage(),
        research_lab=SimpleNamespace(run_cycle=ok_research_cycle),
        trading_lab=SimpleNamespace(run_cycle=failing_trade_cycle),
        close=lambda: None,
    )

    monkeypatch.setattr(app_module, "build_container", lambda _: dummy_container)

    with TestClient(app_module.app) as client:
        response = client.post(
            "/api/trading/run",
            json={},
            headers={"Authorization": "Bearer test-token"},
        )

    payload = response.json()
    assert response.status_code == 500
    assert payload["detail"] == "Trading cycle failed: kaboom"


def test_run_research_queues_work_instead_of_running_it_in_http(monkeypatch) -> None:
    dummy_settings = Settings(
        research_symbols="RELIANCE.NS,TCS.NS",
        use_market_universes=False,
        market_universes="NSE",
        api_auth_token="test-token",
    )

    async def failing_research_cycle(symbols=None, execute_trades=False):
        raise RuntimeError("broken-research")

    async def ok_trading_cycle(symbols=None):
        return {"ok": True}

    dummy_container = SimpleNamespace(
        settings=dummy_settings,
        storage=_DummyStorage(),
        research_lab=SimpleNamespace(run_cycle=failing_research_cycle),
        trading_lab=SimpleNamespace(run_cycle=ok_trading_cycle),
        close=lambda: None,
    )

    monkeypatch.setattr(app_module, "build_container", lambda _: dummy_container)

    with TestClient(app_module.app) as client:
        response = client.post(
            "/api/research/run",
            json={},
            headers={"Authorization": "Bearer test-token"},
        )

    payload = response.json()
    assert response.status_code == 200
    assert payload["status"] == "queued"


def test_operational_routes_fail_closed_without_valid_credentials(monkeypatch) -> None:
    monkeypatch.delenv("PROJECT_INVEST_API_AUTH_TOKEN", raising=False)
    dummy_settings = Settings(
        research_symbols="RELIANCE.NS",
        use_market_universes=False,
        api_auth_token=None,
    )
    called = False

    async def should_not_run(symbols=None):
        nonlocal called
        called = True
        return {"ok": True}

    dummy_container = SimpleNamespace(
        settings=dummy_settings,
        storage=_DummyStorage(),
        research_lab=SimpleNamespace(run_cycle=should_not_run),
        trading_lab=SimpleNamespace(run_cycle=should_not_run),
        close=lambda: None,
    )
    monkeypatch.setattr(app_module, "build_container", lambda _: dummy_container)

    with TestClient(app_module.app) as client:
        response = client.post("/api/trading/run", json={})

    assert response.status_code == 503
    assert called is False


def test_monitoring_routes_report_stored_state_without_ingestion(monkeypatch) -> None:
    dummy_settings = Settings(
        app_name="Terminal Test",
        base_currency="usd",
        research_symbols="RELIANCE.NS",
        use_market_universes=False,
        api_auth_token="test-token",
    )
    dummy_storage = _DummyStorage()
    dummy_container = SimpleNamespace(
        settings=dummy_settings,
        storage=dummy_storage,
        research_lab=object(),
        trading_lab=object(),
        close=lambda: None,
    )
    monkeypatch.setattr(app_module, "build_container", lambda _: dummy_container)

    with TestClient(app_module.app) as client:
        dashboard = client.get("/")
        summary = client.get("/api/portfolio/summary")
        quality = client.get("/api/data-quality")
        compute = client.get("/api/research/compute-status")
        config = client.get("/api/config")

    assert dashboard.status_code == 200
    assert "Terminal Test" in dashboard.text
    assert "Queue Research Cycle" in dashboard.text
    assert summary.json()["state"] == "empty"
    assert summary.json()["base_currency"] == "USD"
    assert quality.json()["status"] == "partial"
    assert "does not fetch" in quality.json()["note"]
    assert dummy_storage.candle_reads == 1
    assert compute.json()["remote_backend"]["status"] == "not_configured"
    assert config.json()["base_currency"] == "USD"
