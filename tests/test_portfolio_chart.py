from datetime import datetime, timedelta, timezone
from random import Random
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from project_invest.api.app import chart_portfolio
from project_invest.config import Settings
from project_invest.domain.models import PortfolioHistorySnapshot, PortfolioSnapshot
from project_invest.services.portfolio_chart import PortfolioChart, portfolio_chart
from project_invest.storage.data_lake import LocalDataLake


def history(values):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [PortfolioHistorySnapshot(snapshot_id=f"p-{i:05}", captured_at=start+timedelta(seconds=i),
        as_of=start, starting_capital=100, cash=v, realized_pnl=0, open_exposure=0,
        total_equity=v, position_count=0) for i, v in enumerate(values)]


def test_projection_keeps_drawdown_witnesses_at_every_budget():
    rng = Random(119)
    rows = history([rng.uniform(80, 120) for _ in range(513)])
    rows[16].total_equity, rows[19].total_equity = 132, 60
    # Independent brute-force reference includes only peaks preceding the trough.
    expected = max(100*(1-rows[j].total_equity/rows[i].total_equity)
                   for j in range(len(rows)) for i in range(j+1))
    for budget in [8, 9, 33, 120, 600]:
        chart = portfolio_chart(rows[::-1], "USD", budget, 30)
        ids = [p.snapshot_id for p in chart.points]
        assert len(ids) <= budget and ids == sorted(set(ids))
        assert ids[0] == rows[0].snapshot_id and ids[-1] == rows[-1].snapshot_id
        assert chart.max_drawdown_pct == pytest.approx(expected)
        assert chart.peak_id == rows[16].snapshot_id and chart.peak_id in ids
        assert chart.trough_id == rows[19].snapshot_id and chart.trough_id in ids
        assert max(p.drawdown_pct for p in chart.points) == pytest.approx(expected)


def test_flat_duplicate_time_gaps_and_absent_positive_peak():
    rows = history([0, 0, 100, 100, 90])
    rows[1].captured_at = rows[0].captured_at
    rows[-1].captured_at += timedelta(days=1)
    chart = portfolio_chart(rows, "USDT", 8, 60)
    assert [p.segment for p in chart.points] == [0, 0, 0, 0, 1]
    assert chart.points[0].drawdown_pct is None and chart.max_drawdown_pct == pytest.approx(10)
    assert portfolio_chart(rows[:2], "USD", 8, 60).max_drawdown_pct is None
    assert portfolio_chart([], "USD", 8, 60).points == []


def test_digest_detects_unplotted_changes_and_survives_display_changes():
    rows = history(range(100, 200))
    compact = portfolio_chart(rows, "USD", 8, 60)
    expanded = portfolio_chart(rows[::-1], "USD", 120, 60)
    assert compact.source_digest == expanded.source_digest
    for row in rows:
        row.captured_at = row.captured_at.astimezone(timezone(timedelta(hours=3)))
    assert portfolio_chart(rows, "USD", 8, 60).source_digest == compact.source_digest
    rows[10].total_equity += 0.25
    changed = portfolio_chart(rows, "USD", 8, 60)
    assert changed.points == compact.points
    assert changed.max_drawdown_pct == compact.max_drawdown_pct
    assert changed.source_digest != compact.source_digest


def test_chart_http_revalidation_and_openapi():
    rows = history([100, 110, 90])
    app = FastAPI()
    from project_invest.api.app import app as production
    route = next(r for r in production.routes if getattr(r, "endpoint", None) is chart_portfolio)
    app.router.routes.append(route)
    app.state.container = SimpleNamespace(storage=SimpleNamespace(load_portfolio_history=lambda limit: rows[-limit:]),
        settings=SimpleNamespace(base_currency="USD", trading_loop_seconds=60))
    with TestClient(app) as client:
        url = "/api/portfolio/chart"
        first = client.get(url)
        assert PortfolioChart.model_validate(first.json()).observed_count == 3
        assert "PortfolioChart" in client.get("/openapi.json").json()["components"]["schemas"]
        headers = {"If-None-Match": "W/" + first.headers["etag"]}
        cached = client.get(url, headers=headers)
        assert cached.status_code == 304 and not cached.content
        rows[2].total_equity = 99
        changed = client.get(url, headers=headers)
        assert changed.status_code == 200 and changed.headers["etag"] != first.headers["etag"]
        assert client.get(url+"?max_points=7").status_code == 422
        assert client.get(url+"?observations=2").json()["observed_count"] == 2
        rows[0].total_equity = float("nan")
        assert client.get(url).status_code == 503


def test_existing_chart_validator_cannot_hide_a_damaged_archive(tmp_path, monkeypatch):
    from project_invest.api.app import app

    storage = LocalDataLake(tmp_path)
    storage.save_portfolio(PortfolioSnapshot.bootstrap(100))
    container = SimpleNamespace(storage=storage, settings=Settings(base_currency="USD", remote_auth_required=False))
    monkeypatch.setattr(app.state, "container", container, raising=False)
    client = TestClient(app)
    url = "/api/portfolio/chart"
    first = client.get(url)
    assert first.status_code == 200
    path = tmp_path / "state" / "portfolio-history.json"
    path.write_bytes(path.read_bytes() + b"broken")
    assert client.get(url, headers={"If-None-Match": first.headers["etag"]}).status_code == 503
    assert client.get("/api/portfolio/history").status_code == 503
