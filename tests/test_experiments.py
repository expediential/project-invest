"""Synthetic offline fixtures test implementation, never count as market evidence."""
import asyncio
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from project_invest.api.experiments import install_experiment_routes
from project_invest.domain.models import ResearchJobStatus
from project_invest.services.experiments import ExperimentEngine, ExperimentSpec
from project_invest.services.equity_history import ingest_equity
from project_invest.services.job_queue import LocalResearchJobExecutor
from project_invest.services.market_atlas import MarketAtlas
from project_invest.services.market_time import equity_daily_bar, sessions, verified_nse_calendar
from project_invest.services.research_methods import build_cross_rows, correlation, simulate
from project_invest.domain.instruments import HistoricalBar
from project_invest.storage.data_lake import LocalDataLake

UTC = timezone.utc
START = datetime(2025, 1, 1, tzinfo=UTC)
END = datetime(2026, 1, 1, tzinfo=UTC)


def crypto(pair="BTC/USDT", hours=8760):
    rows = []
    for i in range(hours):
        opened = START + timedelta(hours=i)
        price = 100 + i * .01 + (i % 7) * .02
        rows.append({"open_time": opened.isoformat(), "available_at": (opened+timedelta(hours=1)).isoformat(),
                     "open": price, "high": price+1, "low": price-1, "close": price+.1, "volume": 10})
    return {"schema_version": 1, "specification": {"interval": "1h"},
            "instrument": {"instrument_id": "BINANCE:SPOT:"+pair, "provider": "binance_public_spot", "asset_class": "crypto_spot"}, "bars": rows}


def equities():
    rows = []
    for i, (day, (opening, _)) in enumerate(sessions(START.date(), END.date())):
        rows.append(equity_daily_bar(opening, {"open": 100+i*.1+(i%5)*.02, "high": 105+i*.1,
            "low": 95+i*.1, "close": 100+i*.1, "volume": 100}, END))
    return {"specification": {"interval": "1d"}, "calendar_version": "NSE-CM-2025-v1",
            "instrument": {"provider": "yahoo", "asset_class": "equity", "instrument_id": "NSE:EQUITY:TCS.NS"}, "bars": rows}


def specification(datasets, kind="trend"):
    return ExperimentSpec(hypothesis="Test a prespecified relationship", kind=kind, datasets=datasets,
        start=START, train_end=datetime(2025,7,1,tzinfo=UTC), validation_end=datetime(2025,10,1,tzinfo=UTC), end=END)


@pytest.fixture
def engine(tmp_path):
    atlas = MarketAtlas(tmp_path / "atlas")
    jobs = LocalDataLake(tmp_path / "legacy")
    return ExperimentEngine(tmp_path / "evidence", atlas, jobs)


def test_official_calendar_special_sessions_holidays_and_unknown_years():
    cal = verified_nse_calendar()
    assert cal.session(date(2025,3,14)) is None
    assert cal.session(date(2025,1,5)) is None
    assert cal.session(date(2025,2,1))[0].hour == 3
    assert cal.session(date(2025,10,21))[0].hour == 8
    assert cal.session(date(2025,10,21))[1].hour == 9
    with pytest.raises(ValueError, match="coverage"):
        cal.session(date(2026,1,1))


@pytest.mark.parametrize(("symbol", "currency"), [("TCS.NS", "INR"), ("RELIANCE.NS", "USD"), (None, "INR"),
                                                   ("RELIANCE.NS", "INR")])
def test_equity_import_verifies_provider_identity_before_saving(engine, symbol, currency):
    async def payload(url, params):
        ts = int(datetime(2025, 1, 2, 4, tzinfo=UTC).timestamp())
        return {"chart": {"result": [{"meta": {"symbol": symbol, "currency": currency}, "timestamp": [ts],
            "indicators": {"quote": [{"open": [100], "high": [101], "low": [99], "close": [100], "volume": [3]}]}}]}}

    request = {"symbol": "RELIANCE.NS", "start": "2025-01-02", "end": "2025-01-03"}
    call = ingest_equity(engine.atlas, request, provider=SimpleNamespace(_fetch_payload=payload))
    if (symbol, currency) == ("RELIANCE.NS", "INR"):
        key = asyncio.run(call).removeprefix("atlas-dataset:")
        assert engine.atlas.dataset(key)["instrument"]["native_symbol"] == symbol
    else:
        with pytest.raises(ValueError, match="requested symbol and INR"):
            asyncio.run(call)


def test_equity_completion_and_midnight_boundary():
    prices = {"open": 100, "high": 110, "low": 90, "close": 105, "volume": 3}
    event = datetime(2025,1,2,0,tzinfo=UTC)
    assert equity_daily_bar(event, prices, datetime(2025,1,2,10,14,tzinfo=UTC)) is None
    bar = equity_daily_bar(event, prices, datetime(2025,1,2,10,15,tzinfo=UTC))
    assert bar["open_time"] == "2025-01-02T03:45:00Z"
    assert bar["publication_time"] is None


def test_fingerprint_deduplication_and_distinct_attempts(engine):
    key = engine.atlas.save_dataset(crypto(hours=48))
    spec = specification({"asset": key})
    a, b = engine.submit(spec), engine.submit(spec)
    assert a["attempt_id"] == b["attempt_id"]
    c = engine.submit(spec, reproduce=True)
    assert c["attempt_id"] != a["attempt_id"] and c["experiment_id"] == a["experiment_id"]
    assert len(engine.jobs.list_jobs()) == 2


@pytest.mark.parametrize("kind", ["buy_hold", "trend", "volatility"])
def test_strategy_execution_reproduction_and_accounting(engine, kind):
    key = engine.atlas.save_dataset(equities())
    spec = specification({"asset": key}, kind)
    attempt = engine.submit(spec)
    executor = LocalResearchJobExecutor(engine.jobs, object(), experiments=engine)
    job = engine.jobs.claim_next_job(executor.worker_id)
    asyncio.run(executor._execute(job))
    result = engine.get(attempt["attempt_id"])
    assert result["status"] == "succeeded"
    assert result["result"]["partitions"]["test"]["metrics"]["observations"] >= 30
    assert result["result"]["partitions"]["test"]["metrics"]["transaction_cost_fraction"] >= 0
    assert engine.jobs.get_job(job.job_id).result_reference == "experiment-attempt:"+job.job_id
    second = engine.submit(spec, reproduce=True)
    asyncio.run(executor._execute(engine.jobs.claim_next_job(executor.worker_id)))
    assert engine.get(second["attempt_id"])["result_checksum"] == result["result_checksum"]
    assert engine.get(second["attempt_id"])["reproduced_checksum_match"] is True


def test_strict_chronological_windows(engine):
    key = engine.atlas.save_dataset(crypto(hours=24))
    original = specification({"asset": key}).model_dump()
    with pytest.raises(ValueError, match="Strictly"):
        ExperimentSpec.model_validate({**original, "train_end": END})


@pytest.mark.parametrize("removed", [0, 17, 71, 72])
def test_crypto_experiment_checks_only_its_requested_candle_grid(engine, removed):
    data = crypto(hours=73)
    missing = data["bars"].pop(removed)
    # A legacy manifest may omit a real gap. A larger snapshot may report an unrelated one.
    data["missing_open_times"] = [missing["open_time"]] if removed == 72 else []
    key = engine.atlas.save_dataset(data)
    spec = ExperimentSpec(hypothesis="Check continuous coverage", kind="buy_hold", datasets={"asset": key},
                          start=START, train_end=START+timedelta(days=1),
                          validation_end=START+timedelta(days=2), end=START+timedelta(days=3))
    attempt = engine.submit(spec)["attempt_id"]
    if removed < 72:
        with pytest.raises(ValueError, match="complete sequence"):
            asyncio.run(engine.run(attempt))
    else:
        asyncio.run(engine.run(attempt))
        result = engine.get(attempt)["result"]
        assert result["partitions"]["test"]["metrics"]["observations"] == 24


@pytest.mark.parametrize(("day", "fails"), [("2025-01-02", False), ("2025-06-02", True)])
def test_equity_experiment_scopes_missing_sessions_to_window(engine, day, fails):
    data = equities()
    data["missing_sessions"] = [day]
    data["bars"] = [bar for bar in data["bars"] if not bar["open_time"].startswith(day)]
    key = engine.atlas.save_dataset(data)
    spec = specification({"asset": key}).model_copy(update={"start": START + timedelta(days=6)})
    attempt = engine.submit(spec)["attempt_id"]
    if fails:
        with pytest.raises(ValueError, match="Missing equity session"):
            asyncio.run(engine.run(attempt))
    else:
        asyncio.run(engine.run(attempt))
        assert engine.get(attempt)["status"] == "succeeded"


@pytest.mark.parametrize(("missing_day", "end", "must_fail"), [
    ("2025-01-01", END, True),
    ("2025-10-21", END, True),  # Special trading hours.
    ("2025-12-31", datetime(2025, 12, 31, 10, 15, tzinfo=UTC), True),
    ("2025-12-31", datetime(2025, 12, 31, 10, 14, tzinfo=UTC), False),
])
def test_equity_experiment_detects_unlisted_missing_sessions(engine, missing_day, end, must_fail):
    data = equities()
    data["bars"] = [bar for bar in data["bars"] if not bar["open_time"].startswith(missing_day)]
    key = engine.atlas.save_dataset(data)
    spec = specification({"asset": key}).model_copy(update={"end": end})
    attempt = engine.submit(spec)["attempt_id"]
    if must_fail:
        with pytest.raises(ValueError, match=f"Missing equity session.*{missing_day}"):
            asyncio.run(engine.run(attempt))
    else:
        asyncio.run(engine.run(attempt))
        assert engine.get(attempt)["status"] == "succeeded"


@pytest.mark.parametrize(("fault", "reason"), [
    ("early_close", "before session publication"),
    ("holiday", "outside the verified daily session grid"),
])
def test_equity_experiment_rejects_mistimed_daily_observations(engine, fault, reason):
    data = equities()
    if fault == "early_close":
        data["bars"][0]["available_at"] = "2025-01-01T10:14:59Z"
    else:
        data["bars"].append({**data["bars"][-1], "open_time": "2025-12-25T03:45:00Z",
                             "available_at": "2025-12-25T10:15:00Z"})
        data["bars"].sort(key=lambda bar: bar["open_time"])
    key = engine.atlas.save_dataset(data)
    attempt = engine.submit(specification({"asset": key}))["attempt_id"]
    with pytest.raises(ValueError, match=reason):
        asyncio.run(engine.run(attempt))


def test_no_data_failure_is_durable(engine):
    key = engine.atlas.save_dataset(crypto(hours=0))
    record = engine.submit(specification({"asset": key}))
    with pytest.raises(ValueError, match="No observations"):
        asyncio.run(engine.run(record["attempt_id"]))
    assert engine.get(record["attempt_id"])["status"] == "failed"
    assert engine.get(record["attempt_id"])["failure_reason"]


def test_cancel_and_recover_outbox(engine):
    key = engine.atlas.save_dataset(crypto(hours=24))
    record = engine.submit(specification({"asset": key}))
    executor = LocalResearchJobExecutor(engine.jobs, object(), experiments=engine)
    executor.request_cancel(record["attempt_id"])
    assert engine.get(record["attempt_id"])["status"] == "cancelled"
    retry = engine.submit(specification({"asset": key}), reproduce=True)
    engine.update(retry["attempt_id"], "running")
    engine.recover()
    assert engine.get(retry["attempt_id"])["status"] == "failed"


def test_recovery_finds_old_unfinished_attempt_under_terminal_history(engine):
    key = engine.atlas.save_dataset(crypto(hours=24))
    record = engine.submit(specification({"asset": key}))
    engine.update(record["attempt_id"], "running")
    with engine.connection() as db:
        db.executemany("INSERT INTO attempts VALUES (?, ?, 'completed', '{}', NULL, NULL)",
                       ((str(n), record["experiment_id"]) for n in range(10000)))
    engine.recover()
    assert engine.get(record["attempt_id"])["status"] == "failed"


def test_attempt_summaries_match_details_without_reading_result(engine):
    key = engine.atlas.save_dataset(crypto(hours=24))
    first = engine.submit(specification({"asset": key}))
    engine.finish(first["attempt_id"], "completed", result={"points": [1, 2, 3]})
    second = engine.submit(specification({"asset": key}), reproduce=True)
    details = [engine.get(r["attempt_id"]) for r in (second, first)]
    assert engine.list() == details
    with engine.connection() as db:
        db.execute("UPDATE attempts SET result='invalid JSON' WHERE id=?", (first["attempt_id"],))
    assert engine.list(include_result=False) == [{k: v for k, v in row.items() if k != "result"} for row in details]


@pytest.mark.parametrize("status", ["succeeded", "failed", "cancelled"])
def test_executor_restart_keeps_committed_experiment_outcome(engine, status):
    key = engine.atlas.save_dataset(crypto(hours=24))
    attempt = engine.submit(specification({"asset": key}))["attempt_id"]
    job = engine.jobs.claim_next_job("previous-process")
    assert job.job_id == attempt
    engine.finish(attempt, status, result={"observations": 24} if status == "succeeded" else None,
                  failure=None if status == "succeeded" else "fixture reason")
    executor = LocalResearchJobExecutor(engine.jobs, object(), experiments=engine)
    executor.recover_interrupted_jobs()
    recovered = engine.jobs.get_job(attempt)
    assert recovered.status.value == status
    saved = engine.get(attempt)
    assert recovered.failure_reason == saved["failure_reason"]
    assert recovered.completed_at == datetime.fromisoformat(saved["completed_at"])
    if status == "succeeded":
        assert recovered.result_reference == "experiment-attempt:" + attempt
        assert recovered.progress == 1


def test_running_cancel_stops_experiment(engine):
    key = engine.atlas.save_dataset(equities())
    record = engine.submit(specification({"asset": key}))
    job = engine.jobs.claim_next_job("test")
    job.cancellation_requested_at = START
    engine.jobs.update_job(job)
    asyncio.run(engine.run(record["attempt_id"]))
    assert engine.get(record["attempt_id"])["status"] == "cancelled"


def test_cross_alignment_excludes_future_and_missing_sessions():
    data = {"equity": equities(), "btc": crypto(), "eth": crypto("ETH/USDT")}
    spec = specification({role: "0"*64 for role in data}, "cross_market")
    rows, _ = build_cross_rows(spec, data)
    assert len(rows) > 200
    assert all(r["feature_available_at"] < r["decision_time"] < r["target_available_at"] for r in rows)
    # Changing prices after the first decision cannot alter that decision's features.
    cutoff = datetime.fromisoformat(rows[0]["decision_time"])
    for bar in data["btc"]["bars"]:
        if datetime.fromisoformat(bar["open_time"]) >= cutoff:
            for name in ("open", "high", "low", "close"):
                bar[name] *= 3
    changed, _ = build_cross_rows(spec, data)
    assert changed[0] == rows[0]
    data["equity"]["bars"].pop(1)
    after, omissions = build_cross_rows(spec, data)
    assert len(after) == len(rows)-2 and len(omissions) >= 2


def test_cross_report_and_training_only_threshold(engine):
    data = {"equity": equities(), "btc": crypto(), "eth": crypto("ETH/USDT")}
    keys = {role: engine.atlas.save_dataset(value) for role, value in data.items()}
    spec = specification(keys, "cross_market")
    record = engine.submit(spec)
    asyncio.run(engine.run(record["attempt_id"]))
    result = engine.get(record["attempt_id"])["result"]
    assert len(result["associations"]) == 4
    assert result["conclusion"] in {"unsupported", "exploratory_association", "inconclusive"}
    threshold = result["event_study"]["training_threshold"]
    for row in data["btc"]["bars"]:
        if datetime.fromisoformat(row["open_time"]) >= spec.validation_end:
            row["close"] = row["high"]
    keys["btc"] = engine.atlas.save_dataset(data["btc"])
    second = engine.submit(specification(keys, "cross_market"))
    asyncio.run(engine.run(second["attempt_id"]))
    assert engine.get(second["attempt_id"])["result"]["event_study"]["training_threshold"] == threshold


def test_statistical_undefined_values():
    assert correlation([1,1,1], [1,2,3]) is None
    assert correlation([], []) is None
    assert correlation([1,2,3], [3,2,1]) == pytest.approx(-1)


def test_buy_hold_fees_slippage_and_cash_reconciliation():
    bars = [HistoricalBar(open_time=START+timedelta(days=i), available_at=START+timedelta(days=i+1),
            open=100+10*i, close=110+10*i, high=110+10*i, low=100+10*i, volume=1) for i in range(2)]
    async def checkpoint():
        pass
    result = asyncio.run(simulate(bars, START, START+timedelta(days=2), "buy_hold", 5, .01, 10, 20, 365, checkpoint))
    expected = 120 * (1-.002) * (1-.001) / (100 * (1+.002) * (1+.001)) - 1
    assert result["metrics"]["total_return"] == pytest.approx(expected)
    assert result["metrics"]["sharpe"] is None


def test_partition_cannot_use_a_label_closing_after_its_boundary():
    bars = [HistoricalBar(open_time=START, available_at=START+timedelta(days=1),
                          open=100, high=110, low=90, close=105, volume=1)]
    async def checkpoint():
        pass
    with pytest.raises(ValueError, match="No observations"):
        asyncio.run(simulate(bars, START, START+timedelta(hours=12), "buy_hold", 5, .01, 0, 0, 365, checkpoint))


def test_reproduce_compares_to_selected_attempt_after_a_later_failure(engine):
    key = engine.atlas.save_dataset(equities())
    spec = specification({"asset": key})
    original = engine.submit(spec)["attempt_id"]
    asyncio.run(engine.run(original))
    newer = engine.submit(spec, reproduce=True)["attempt_id"]
    engine.finish(newer, "failed", failure="interrupted before evaluation")
    repeat = engine.reproduce(original)
    assert repeat["reproduces_attempt"] == original
    asyncio.run(engine.run(repeat["attempt_id"]))
    assert engine.get(repeat["attempt_id"])["reproduced_checksum_match"] is True


def test_code_change_refuses_exact_reproduction(engine, monkeypatch):
    key = engine.atlas.save_dataset(equities())
    record = engine.submit(specification({"asset": key}))
    monkeypatch.setattr("project_invest.services.experiments.code_fingerprint", lambda: "new-code")
    with pytest.raises(ValueError, match="Research code changed"):
        engine.reproduce(record["attempt_id"])


def test_schema_reopen_and_outbox_repair(engine):
    key = engine.atlas.save_dataset(equities())
    spec = specification({"asset": key})
    original_create = engine.jobs.create_job
    def unavailable(job):
        raise OSError("simulated queue outage")
    engine.jobs.create_job = unavailable
    with pytest.raises(OSError):
        engine.submit(spec)
    engine.jobs.create_job = original_create
    reopened = ExperimentEngine(engine.path.parent, engine.atlas, engine.jobs)
    reopened.recover()
    record = reopened.list()[0]
    assert engine.jobs.get_job(record["attempt_id"]).status == ResearchJobStatus.QUEUED


def test_cross_small_sample_is_inconclusive(engine):
    data = {"equity": equities(), "btc": crypto(hours=96), "eth": crypto("ETH/USDT", hours=96)}
    keys = {role: engine.atlas.save_dataset(value) for role, value in data.items()}
    record = engine.submit(specification(keys, "cross_market"))
    asyncio.run(engine.run(record["attempt_id"]))
    result = engine.get(record["attempt_id"])["result"]
    assert result["conclusion"] == "inconclusive" and result["rejection_reasons"]


def test_terminal_result_is_not_rerun(engine):
    key = engine.atlas.save_dataset(equities())
    record = engine.submit(specification({"asset": key}))
    asyncio.run(engine.run(record["attempt_id"]))
    checksum = engine.get(record["attempt_id"])["result_checksum"]
    with pytest.raises(ValueError, match="not queued"):
        asyncio.run(engine.run(record["attempt_id"]))
    assert engine.get(record["attempt_id"])["result_checksum"] == checksum


def test_dataset_tampering_rejected(engine):
    key = engine.atlas.save_dataset(equities())
    record = engine.submit(specification({"asset": key}))
    with engine.atlas.connection() as db:
        db.execute("UPDATE datasets SET payload='{}' WHERE fingerprint=?", (key,))
    with pytest.raises(ValueError, match="checksum"):
        asyncio.run(engine.run(record["attempt_id"]))


def test_api_auth_comparison_and_failure_states(engine):
    app = FastAPI()
    app.state.experiments = engine
    app.state.market_atlas = engine.atlas
    app.state.container = SimpleNamespace(storage=engine.jobs)
    app.state.job_executor = object()
    def authorize(request):
        if request.headers.get("authorization") != "Bearer test":
            raise HTTPException(401, "Authentication required")
    install_experiment_routes(app, authorize)
    key = engine.atlas.save_dataset(equities())
    payload = specification({"asset": key}).model_dump(mode="json")
    with TestClient(app) as client:
        assert client.post("/api/experiments", json=payload).status_code == 401
        response = client.post("/api/experiments", json=payload, headers={"Authorization": "Bearer test"})
        assert response.status_code == 202
        attempt = response.json()["attempt_id"]
        assert client.get("/api/experiments/compare", params={"left": attempt, "right": attempt}).json()["same_data_and_windows"]
        assert client.get("/api/experiments/missing").status_code == 404
        assert "Ledger unavailable" in client.get("/research").text
        assert client.get("/api/research/calendar").json()["covered_years"] == [2025]


def test_experiment_duration_includes_partial_days():
    data = specification({"asset": "0"*64}).model_dump()
    with pytest.raises(ValueError, match="366 days"):
        ExperimentSpec.model_validate({**data, "end": START + timedelta(days=366, seconds=1)})


def test_constant_equity_has_measured_zero_volatility():
    from project_invest.services.research_methods import metrics
    result = metrics([1.0]*31, 0, [], 252)
    assert result["annualized_volatility"] == 0 and result["sharpe"] is None


def test_cross_final_partial_day():
    data = {"equity": equities(), "btc": crypto(hours=144), "eth": crypto("ETH/USDT", hours=144)}
    spec = specification({role: "0"*64 for role in data}, "cross_market")
    spec = spec.model_copy(update={"end": START + timedelta(days=5)})
    spec = spec.model_copy(update={"end": START + timedelta(days=2, hours=13)})
    rows, _ = build_cross_rows(spec, data)
    assert datetime.fromisoformat(rows[-1]["decision_time"]).date() == date(2025, 1, 3)


def test_cross_rejects_shifted_equity_open():
    data = {"equity": equities(), "btc": crypto(hours=144), "eth": crypto("ETH/USDT", hours=144)}
    spec = specification({role: "0"*64 for role in data}, "cross_market")
    spec = spec.model_copy(update={"end": START + timedelta(days=5)})
    row = data["equity"]["bars"][1]
    row["open_time"] = (datetime.fromisoformat(row["open_time"].replace("Z", "+00:00")) + timedelta(minutes=3)).isoformat()
    rows, omitted = build_cross_rows(spec, data)
    assert not rows
    assert any("verified session timing" in entry["reason"] for entry in omitted)


def test_cross_rejects_early_crypto_close():
    data = {"equity": equities(), "btc": crypto(hours=144), "eth": crypto("ETH/USDT", hours=144)}
    spec = specification({role: "0"*64 for role in data}, "cross_market")
    spec = spec.model_copy(update={"end": START + timedelta(days=5)})
    bar = data["btc"]["bars"][14]
    bar["available_at"] = (START + timedelta(hours=14, minutes=1)).isoformat()
    rows, omitted = build_cross_rows(spec, data)
    assert all(not row["decision_time"].startswith("2025-01-02") for row in rows)
    assert any(row["date"] == "2025-01-02" and "crypto" in row["reason"] for row in omitted)


def test_cross_feature_stamp_uses_delayed_earlier_bar():
    data = {"equity": equities(), "btc": crypto(hours=144), "eth": crypto("ETH/USDT", hours=144)}
    spec = specification({role: "0"*64 for role in data}, "cross_market")
    spec = spec.model_copy(update={"end": START + timedelta(days=5)})
    observed = START + timedelta(days=1, hours=3, minutes=35)
    data["eth"]["bars"][14]["available_at"] = observed.isoformat()
    rows, _ = build_cross_rows(spec, data)
    assert datetime.fromisoformat(rows[0]["feature_available_at"]) == observed + timedelta(minutes=1)


def test_instrument_code_participates_in_fingerprint(monkeypatch):
    from pathlib import Path
    from project_invest.services.experiments import code_fingerprint

    original = Path.read_bytes
    before = code_fingerprint()
    monkeypatch.setattr(Path, "read_bytes", lambda path: original(path) + (b"# change" if path.name == "instruments.py" else b""))
    assert before != code_fingerprint()


def test_cross_rejects_crypto_disguised_as_equity(engine):
    data = {"equity": equities(), "btc": crypto(hours=144), "eth": crypto("ETH/USDT", hours=144)}
    spec = specification({role: "0"*64 for role in data}, "cross_market")
    spec = spec.model_copy(update={"end": START + timedelta(days=5)})
    data["equity"]["instrument"] = data["btc"]["instrument"]
    keys = {role: engine.atlas.save_dataset(payload) for role, payload in data.items()}
    attempt = engine.submit(specification(keys, "cross_market"))
    with pytest.raises(ValueError, match="NSE daily equity"):
        asyncio.run(engine.run(attempt["attempt_id"]))


def test_correlation_survives_small_return_units():
    assert correlation([1e-150, 2e-150, 3e-150], [3e-150, 2e-150, 1e-150]) == pytest.approx(-1)


def test_empirical_quantile_interpolates_and_keeps_endpoints():
    from project_invest.services.research_methods import quantile

    assert [quantile([100, 0], p) for p in (0, .8, 1)] == pytest.approx([0, 80, 100])


def test_passive_benchmark_avoids_history_slicing():
    class BenchmarkBars(list):
        def __getitem__(self, key):
            assert not isinstance(key, slice)
            return super().__getitem__(key)

    bars = BenchmarkBars(HistoricalBar.model_validate(bar) for bar in crypto(hours=12)["bars"])
    result = asyncio.run(simulate(bars, START, END, "buy_hold", 4, .01, 0, 0, 8760, lambda: asyncio.sleep(0)))
    assert result["metrics"]["total_return"] == pytest.approx(bars[-1].close / bars[0].open - 1)


def test_dataset_picker_applies_limit_after_excluding_empty_snapshots(engine):
    good = engine.atlas.save_dataset(crypto(hours=2))
    empty = engine.atlas.save_dataset(crypto(hours=0))
    assert [row["fingerprint"] for row in engine.atlas.datasets(limit=1)] == [good]
    assert engine.atlas.dataset(empty)["bars"] == []


def test_drawdown_duration_resets_on_recovery():
    from project_invest.services.research_methods import metrics

    result = metrics([1, .8, .9, 1, 1.2, .9], 0, [], 252)
    assert result["longest_underwater_intervals"] == 2
    assert result["ending_drawdown"] == pytest.approx(.25)
    assert result["max_drawdown"] == pytest.approx(.25)


def test_downside_risk_counts_flat_and_positive_periods_in_denominator():
    from project_invest.services.research_methods import metrics

    curve = [1.0] * 30 + [.9]
    observed = metrics(curve, 0, [], 30)
    assert observed["annualized_downside_deviation"] == pytest.approx(.1)
    assert observed["sortino"] == pytest.approx(-1)
    assert metrics([1.0] * 31, 0, [], 30)["sortino"] is None
    assert metrics([1, .9], 0, [], 30)["annualized_downside_deviation"] is None


def test_interval_return_distribution_uses_adjacent_valuations():
    from project_invest.services.research_methods import metrics

    observed = metrics([1, 1.1, .88, .88], 0, [], 252)
    assert [observed[k] for k in ("worst_interval_return", "median_interval_return", "best_interval_return")] == pytest.approx([-.2, 0, .1])
    assert metrics([1], 0, [], 252)["median_interval_return"] is None


def test_turnover_counts_entry_and_terminal_sale():
    bar = HistoricalBar(open_time=START, available_at=START + timedelta(hours=1),
                        open=100, close=120, low=100, high=120, volume=1)
    result = asyncio.run(simulate([bar], START, END, "buy_hold", 5, .01, 0, 0, 8760, lambda: asyncio.sleep(0)))
    assert result["metrics"]["traded_notional_per_initial_capital"] == pytest.approx(2.2)


def test_holdout_comparison_uses_matching_windows(engine):
    attempt = engine.submit(specification({"asset": engine.atlas.save_dataset(equities())}, "buy_hold"))
    asyncio.run(engine.run(attempt["attempt_id"]))
    result = engine.get(attempt["attempt_id"])["result"]
    comparison = result["holdout_comparison"]
    assert comparison["excess_return_over_buy_hold"] == 0
    expected = result["baseline"]["metrics"]["total_return"] - result["cost_sensitivity"]["metrics"]["total_return"]
    assert comparison["return_lost_to_doubled_costs"] == pytest.approx(expected)
    assert expected > 0


def test_constant_training_features_explain_inconclusive_event_comparison(monkeypatch):
    from project_invest.services import research_methods as methods

    spec = specification({role: "0"*64 for role in ("btc", "eth", "equity")}, "cross_market")
    rows = [{"decision_time": (start + timedelta(days=i)).isoformat(),
             "target_available_at": (start + timedelta(days=i, hours=1)).isoformat(),
             "absolute_gap": .01, "btc_rv": .02, "eth_rv": .02, "btc_return": 0, "eth_return": 0}
            for start in (START, spec.train_end, spec.validation_end) for i in range(31)]
    monkeypatch.setattr(methods, "build_cross_rows", lambda *_: (rows, []))
    result = asyncio.run(methods.cross_report(spec, {}, lambda: asyncio.sleep(0)))
    assert result["event_study"]["training_nonevent_n"] == 0
    assert "Training threshold yields only one event group" in result["rejection_reasons"]


def test_historical_measurements_do_not_coerce_boolean_feed_values():
    bar = crypto(hours=1)["bars"][0]
    for field in ("open", "high", "low", "close", "volume"):
        with pytest.raises(ValueError, match="Boolean OHLCV"):
            HistoricalBar.model_validate({**bar, field: True})
    assert HistoricalBar.model_validate({**bar, "volume": "12.5"}).volume == 12.5


def test_research_page_exposes_holdout_comparison_in_percentage_points():
    from project_invest.api.research_ui import research_page

    page = research_page("experiments")
    assert "Return above buy-and-hold" in page and "Return lost at double costs" in page
    assert "comparison.excess_return_over_buy_hold" in page and " + ' pp'" in page
