from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from project_invest.config import Settings
from project_invest.container import build_container
from project_invest.domain.models import Candle, SignalAction, TradeSignal, utc_now
from project_invest.services.decision_evidence import DecisionEvidence, fingerprint
from project_invest.services.strategy_signals import StrategySignalEngine

START = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)


def bars(now, count=100, source="mock"):
    return [Candle(symbol="ABC",timestamp=now-timedelta(minutes=5*(count-i)),
        open=100,high=101,low=99,close=100,volume=100,data_source=source) for i in range(count)]


def chosen():
    return TradeSignal(symbol="ABC",action=SignalAction.HOLD,confidence=0,strategy_id="chosen",reason="Wait",timestamp=START)


def capture(ledger, now=START, engine=None):
    return ledger.capture("ABC","5m",bars(now),"sideways",chosen(),False,engine or StrategySignalEngine(),now=now)


def future(now=START, exit_price=110):
    return [Candle(symbol="ABC",timestamp=now+timedelta(minutes=5*(i+1)),
        open=100,high=max(111,exit_price),low=min(99,exit_price),close=exit_price if i==1 else 100,
        volume=100,data_source="mock") for i in range(2)]


class BuyEngine:
    def required_bars(self, genome):
        return 20

    def generate_signal(self, genome, candles, has_position=False):
        return TradeSignal(symbol="ABC",action=SignalAction.BUY,confidence=.5,strategy_id=genome.strategy_id,reason="fixture")


def test_frozen_decision_is_idempotent_replayable_and_not_backfilled(tmp_path):
    ledger = DecisionEvidence(tmp_path,horizon=2)
    episode = capture(ledger)
    first = ledger.overview()["episodes"][0]
    assert datetime.fromisoformat(first["decision"]["entry_at"]) > START
    assert fingerprint(first["decision"]["inputs"]) == first["decision"]["input_hash"]
    assert capture(ledger) is None
    assert capture(ledger,START+timedelta(minutes=5)) is None  # no overlapping windows
    reopened = DecisionEvidence(tmp_path,horizon=2)
    assert reopened.replay(episode,StrategySignalEngine())["matched"]
    assert reopened.overview()["episodes"][0] == first
    assert reopened.settle("ABC","5m",future(),now=START+timedelta(minutes=14)) is None
    assert reopened.learning("ABC","5m","mock","sideways",as_of=START+timedelta(minutes=14))["families"] == []
    assert reopened.settle("ABC","5m",future(),now=START+timedelta(minutes=15)) == "resolved"
    assert reopened.settle("ABC","5m",future(exit_price=90),now=START+timedelta(minutes=20)) is None
    assert reopened.overview()["episodes"][0]["outcome"]["exit_price"] == 110


def test_concurrent_capture_creates_exactly_one_record(tmp_path):
    ledger = DecisionEvidence(tmp_path,horizon=2)
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(lambda _:capture(ledger),range(4)))
    assert sum(result is not None for result in results) == 1
    assert ledger.overview()["counts"] == {"pending":1}


def test_new_families_replay_and_learn_only_after_settlement(tmp_path):
    ledger = DecisionEvidence(tmp_path,horizon=2,min_samples=4)
    engine = StrategySignalEngine()
    families = {"aroon","chaikin_money_flow","roc","cci"}
    for i in range(4):
        now = START + timedelta(minutes=20*i)
        history = [bar.model_copy(update={"low":50+j/2,"open":50+j/2,"close":51+j/2,"high":51+j/2})
                   for j,bar in enumerate(bars(now))]
        episode = ledger.capture("ABC","5m",history,"trending",chosen(),False,engine,now=now)
        assert ledger.replay(episode,engine)["matched"]
        frozen = ledger.overview(limit=1)["episodes"][0]["decision"]["candidates"]
        assert {c["family"] for c in frozen if c["family"] in families and c["action"]=="BUY"} == families
        due = now + timedelta(minutes=15)
        before = ledger.learning("ABC","5m","mock","trending",as_of=due)["bias"]
        assert all(before.get(family,0) == 0 for family in families)
        assert ledger.settle("ABC","5m",future(now),now=due) == "resolved"
    after = ledger.learning("ABC","5m","mock","trending",as_of=due)
    assert all(0 < after["bias"][family] <= .05 for family in families)
    assert all(f["active_samples"] == 4 for f in after["families"] if f["family"] in families)


@pytest.mark.parametrize("failure", ["missing", "source", "implementation"])
def test_incomplete_or_incompatible_outcomes_are_excluded(tmp_path,failure):
    ledger = DecisionEvidence(tmp_path,horizon=2)
    capture(ledger)
    observed = future()
    if failure == "missing":
        observed = observed[1:]
    elif failure == "source":
        observed = [b.model_copy(update={"data_source":"yahoo"}) for b in observed]
    else:
        ledger.implementation = "new-version"
    assert ledger.settle("ABC","5m",observed,now=START+timedelta(minutes=15)) == "excluded"
    assert ledger.learning("ABC","5m","mock","sideways",as_of=START+timedelta(hours=1))["bias"] == {}


def test_learning_uses_only_mature_scope_matched_samples_and_cost_stress(tmp_path):
    ledger = DecisionEvidence(tmp_path,horizon=2,min_samples=4)
    for i in range(4):
        now = START+timedelta(minutes=20*i)
        capture(ledger,now,BuyEngine())
        ledger.settle("ABC","5m",future(now),now=now+timedelta(minutes=15))
        learned = ledger.learning("ABC","5m","mock","sideways",as_of=now+timedelta(minutes=15))
        if i < 3:
            assert all(value == 0 for value in learned["bias"].values())
    assert all(0 < value <= .05 for value in learned["bias"].values())
    assert ledger.learning("ABC","5m","mock","sideways",as_of=START)["bias"] == {}
    assert ledger.learning("ABC","5m","yahoo","sideways")["bias"] == {}
    assert ledger.learning("ABC","5m","mock","trending")["bias"] == {}
    assert DecisionEvidence(tmp_path,horizon=2,fee_bps=4).learning("ABC","5m","mock","sideways")["bias"] == {}
    outcome = ledger.overview()["episodes"][0]["outcome"]
    assert outcome["selected_return"] == 0
    assert 0 < outcome["candidates"][0]["net_return"] < .1
    assert outcome["candidates"][0]["stress_return"] < outcome["candidates"][0]["net_return"]


def test_positive_edge_that_disappears_under_cost_stress_gets_no_boost(tmp_path):
    ledger = DecisionEvidence(tmp_path,horizon=2,min_samples=4,fee_bps=10,slippage_bps=10)
    for i in range(4):
        now = START+timedelta(minutes=i*20)
        capture(ledger,now,BuyEngine())
        ledger.settle("ABC","5m",future(now,exit_price=100.6),now=now+timedelta(minutes=15))
    learned = ledger.learning("ABC","5m","mock","sideways")
    assert all(f["mean_net_return"]>0 and f["stress_mean_return"]<0 and f["adjustment"]==0 for f in learned["families"])


@pytest.mark.parametrize("column,value", [("id","changed"), ("outcome",None), ("payload",'{}'),("outcome",'{}'),("regime",'trending'),("resolved_at",START.isoformat())])
def test_tampered_records_are_rejected(tmp_path,column,value):
    ledger = DecisionEvidence(tmp_path,horizon=2)
    capture(ledger)
    ledger.settle("ABC","5m",future(),now=START+timedelta(minutes=15))
    with ledger.connect() as db:
        db.execute(f"UPDATE episodes SET {column}=?",(value,))
    with pytest.raises(ValueError,match="mismatch"):
        ledger.overview()


def test_future_and_duplicate_inputs_are_rejected(tmp_path):
    ledger = DecisionEvidence(tmp_path,horizon=2)
    for data in (bars(START+timedelta(minutes=5)), bars(START)+bars(START)[-1:]):
        with pytest.raises(ValueError):
            ledger.capture("ABC","5m",data,"sideways",chosen(),False,StrategySignalEngine(),now=START)
    assert ledger.overview()["counts"] == {}


@pytest.mark.parametrize("delay,expected_entry", [(5, 10), (11, None), (-1, None)])
def test_capture_uses_admission_clock_after_calculation(tmp_path, monkeypatch, delay, expected_entry):
    ledger = DecisionEvidence(tmp_path, horizon=2)
    admitted = START + timedelta(minutes=delay)
    clock = iter((START, admitted))
    monkeypatch.setattr("project_invest.services.decision_evidence.utc_now", lambda: next(clock))
    episode = ledger.capture("ABC", "5m", bars(START), "sideways", chosen(), False, BuyEngine())
    if expected_entry is None:
        assert episode is None and ledger.overview()["counts"] == {}
    else:
        decision = ledger.overview()["episodes"][0]["decision"]
        assert decision["created_at"] == admitted.isoformat()
        assert decision["entry_at"] == (START + timedelta(minutes=expected_entry)).isoformat()


def test_slow_capture_cannot_block_or_overlap_a_newer_settled_window(tmp_path):
    ledger = DecisionEvidence(tmp_path, horizon=2)
    calculating, resume = Event(), Event()

    class SlowEngine(BuyEngine):
        def generate_signal(self, *args, **kwargs):
            calculating.set()
            assert resume.wait(10)
            return super().generate_signal(*args, **kwargs)

    newer = START + timedelta(minutes=5)
    with ThreadPoolExecutor(max_workers=1) as pool:
        delayed = pool.submit(capture, ledger, START, SlowEngine())
        try:
            assert calculating.wait(5)
            assert capture(ledger, newer, BuyEngine())
            assert ledger.settle("ABC", "5m", future(newer), now=newer + timedelta(minutes=15)) == "resolved"
        finally:
            resume.set()
        assert delayed.result(timeout=5) is None
    assert ledger.overview()["counts"] == {"resolved": 1}


def test_failed_refresh_keeps_due_window_pending_until_verified_recovery(tmp_path, monkeypatch):
    container = build_container(Settings(_env_file=None,environment="test",market_data_provider="mock",
        allow_mock_data=True,use_market_universes=False,research_symbols=["ABC"],data_root=tmp_path,
        trading_interval="5m",decision_evidence_horizon=2,job_executor_enabled=False,runtime_monitor_enabled=False))
    try:
        ledger = container.decision_evidence
        capture(ledger)
        outage = True
        async def ingest(symbol, interval, lookback):
            if outage:
                container.ingestion.last_fetch_errors[(symbol,interval)] = "offline"
                return "cache", bars(START) + future()[1:]
            container.ingestion.last_fetch_errors.clear()
            return "mock", bars(START) + future()
        monkeypatch.setattr(container.ingestion, "ingest_symbol", ingest)
        asyncio.run(container.trading_lab.run_cycle(["ABC"]))
        assert ledger.overview()["counts"] == {"pending":1}
        outage = False
        asyncio.run(container.trading_lab.run_cycle(["ABC"]))
        assert ledger.overview()["counts"] == {"resolved":1}
        assert ledger.overview()["episodes"][0]["outcome"]["exit_price"] == 110
    finally:
        container.close()


def test_real_paper_check_captures_hold_and_api_replays_without_orders(tmp_path,monkeypatch):
    import project_invest.api.app as api_module
    container = build_container(Settings(_env_file=None,environment="test",market_data_provider="mock",allow_mock_data=True,
        use_market_universes=False,research_symbols=["ABC"],data_root=tmp_path,population_size=8,generations=1,
        job_executor_enabled=False,runtime_monitor_enabled=False))
    report = asyncio.run(container.trading_lab.run_cycle(["ABC"]))
    assert report.decision_evidence_error is None
    assert container.storage.load_trades() == []
    episode = container.decision_evidence.overview()["episodes"][0]
    assert episode["decision"]["selected"]["action"] == "HOLD"
    assert datetime.fromisoformat(episode["decision"]["created_at"]) <= utc_now()
    monkeypatch.setattr(api_module,"build_container",lambda settings:container)
    with TestClient(api_module.app) as client:
        result = client.get('/api/research/decision-evidence')
        assert result.status_code == 200 and result.json()["counts"]["pending"] == 1
        result = client.get('/api/research/decision-evidence/'+episode["id"]+'/replay')
        assert result.status_code == 200 and result.json()["matched"]
        assert client.get('/api/research/decision-evidence/bad/replay').status_code == 422
        assert client.get('/api/research/decision-evidence/'+'0'*64+'/replay').status_code == 404
        with container.decision_evidence.connect() as db:
            db.execute("UPDATE episodes SET payload=?",(json.dumps({}),))
        assert client.get('/api/research/decision-evidence').status_code == 503
        after = asyncio.run(container.trading_lab.run_cycle(["ABC", "XYZ"]))
        assert "ABC:" in after.decision_evidence_error and "checksum mismatch" in after.decision_evidence_error
        with container.decision_evidence.connect() as db:
            assert db.execute("SELECT state FROM episodes WHERE symbol='XYZ'").fetchone()["state"] == "pending"
        assert container.storage.load_latest_report(stream="trading").decision_evidence_error
        container.decision_evidence.path = tmp_path / "missing-directory" / "decisions.sqlite"
        assert client.get('/api/research/decision-evidence/'+episode["id"]+'/replay').status_code == 503
    assert container.storage.load_trades() == []
