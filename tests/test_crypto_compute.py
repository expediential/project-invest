import asyncio
from datetime import datetime, timedelta, timezone
import math

import pytest
from fastapi.testclient import TestClient

from project_invest.config import Settings
from project_invest.container import build_container
from project_invest.domain.models import (
    Candle,
    SignalAction,
    StrategyGenome,
    TradeSignal,
)
from project_invest.profiles import profile_environment
from project_invest.providers.base import MarketDataProviderError
from project_invest.services.compute import allocated_cpus, cuda_info, screen_candidates
from project_invest.services.strategy_catalog import catalog_genomes


def test_crypto_profile_is_isolated_and_consistent(tmp_path):
    env = profile_environment("crypto", "cpu", tmp_path)
    configured = Settings(
        _env_file=None,
        **{
            key.removeprefix("PROJECT_INVEST_").lower(): value
            for key, value in env.items()
        },
    )
    assert configured.base_currency == "USDT"
    assert configured.market_data_provider == "binance"
    assert configured.research_interval == configured.trading_interval == "15m"
    assert configured.trading_loop_seconds == 60
    assert configured.lookback_bars == 365 * 96
    assert configured.trading_lookback_bars == 480
    assert configured.data_root == tmp_path / "runtime" / "crypto_paper"
    assert configured.execution_markets == ["CRYPTO"]


def test_crypto_profile_rejects_mixed_currency_and_universe():
    with pytest.raises(ValueError, match="explicit pairs"):
        Settings(
            _env_file=None,
            market_data_provider="binance",
            base_currency="USDT",
            research_symbols=["BTC/USDT"],
        )


def configured(tmp_path, **kwargs):
    return build_container(
        Settings(
            _env_file=None,
            environment="test",
            market_data_provider="mock",
            allow_mock_data=True,
            data_root=tmp_path,
            use_market_universes=False,
            research_symbols=["BTC/USDT"],
            execution_markets=["CRYPTO"],
            base_currency="USDT",
            paper_quantity_step=0.000001,
            starting_capital=10000,
            population_size=6,
            generations=1,
            **kwargs,
        )
    )


def test_all_eligible_rules_survive_higher_scoring_ineligible_family_members(tmp_path, monkeypatch):
    from project_invest.domain.models import BacktestMetrics, EvolutionReport, StrategyEvaluation

    container = configured(tmp_path)
    try:
        engine = container.evolution_engine
        population = [StrategyGenome(strategy_id=f"candidate-{i}", short_window=4+i) for i in range(7)]
        metrics = BacktestMetrics(trades=50, win_rate=.7, profit_factor=2, total_return=.08,
                                  sharpe_ratio=1.2, max_drawdown=.03, final_equity=10800)
        def evaluate(symbol, bars, genome):
            index = population.index(genome)
            validation = metrics if index >= 5 else metrics.model_copy(update={"trades": 0})
            return StrategyEvaluation(genome=genome, metrics=metrics, validation_metrics=validation,
                                      robustness_score=0, score=10-index)
        monkeypatch.setattr(engine, "_evaluate", evaluate)
        report = engine._evolve_population("BTC/USDT", candles(), population, False, None, 1, [])
        assert report.champion.genome == population[0]
        assert all(item.genome != population[6] for item in report.leaderboard + report.family_finalists + report.catalog_trials)
        restored = EvolutionReport.model_validate_json(report.model_dump_json())
        admitted = [item.genome for item in restored.selection_candidates() if container.promotion_gate.assess(item).approved]
        assert admitted == population[5:]
        assert EvolutionReport.model_validate(report.model_dump(exclude={"promotion_finalists"})).promotion_finalists == []
    finally:
        container.close()


def test_intraday_screen_shares_limited_trials_without_changing_within_family_rank(tmp_path, monkeypatch):
    container = configured(tmp_path)
    try:
        engine = container.evolution_engine
        engine.crypto_intraday = True
        aroon = next(g for g in catalog_genomes() if g.family == "aroon")
        other = next(g for g in catalog_genomes() if g.family == "mean_reversion")
        another = aroon.model_copy(update={"long_window": 32, "strategy_id": "second"})
        candidates = [another, other, aroon]
        def screen(*args, require_rule_exits):
            assert require_rule_exits == engine.crypto_intraday
            return [.5, .4, .6]
        monkeypatch.setattr("project_invest.services.compute.screen_candidates", screen)
        assert engine._rank_screened(candles(200), candidates) == [aroon, other, another]
        engine.crypto_intraday = False
        assert engine._rank_screened(candles(200), candidates) == [aroon, another, other]
    finally:
        container.close()


def test_intraday_search_samples_reproducible_longer_windows_and_filters(tmp_path):
    from project_invest.services.strategy_evolution import trading_rule

    container = configured(tmp_path)
    try:
        engine = container.evolution_engine
        engine.crypto_intraday = True
        engine.random.seed(321)
        population = [engine._random_genome() for _ in range(100)]
        assert any(g.long_window > 52 and g.breakout_lookback > 28 for g in population)
        assert any(g.long_window < 48 for g in population)
        assert len({g.entry_filter for g in population}) == 6
        engine.random.seed(321)
        assert [trading_rule(g) for g in population] == [trading_rule(engine._random_genome()) for _ in population]
    finally:
        container.close()


def test_profit_factor_verdict_is_independent_of_account_units_for_lossless_folds(tmp_path):
    from types import SimpleNamespace
    from project_invest.domain.models import BacktestMetrics, StrategyEvaluation

    container = configured(tmp_path)
    try:
        scores = []
        for capital in (10, 10000):
            gain = capital * .001
            trades = [SimpleNamespace(pnl=gain)] * 25
            curve = [capital + i * gain for i in range(26)]
            metrics = container.backtester._build_metrics(capital, curve[-1], curve, trades)
            assert metrics.profit_factor is None and metrics.gross_loss == 0
            assert metrics.gross_profit == pytest.approx(gain * 25)
            assert BacktestMetrics.model_validate_json(metrics.model_dump_json()) == metrics
            evaluation = StrategyEvaluation(genome=StrategyGenome(), metrics=metrics, validation_metrics=metrics,
                                            robustness_score=0, score=0)
            assert container.promotion_gate.assess(evaluation).approved
            scores.append(container.evolution_engine._metrics_score(metrics))
        assert scores[0] == pytest.approx(scores[1])
        with pytest.raises(ValueError, match="zero gross loss"):
            BacktestMetrics.model_validate({**metrics.model_dump(), "gross_loss": 1})
    finally:
        container.close()


def test_fractional_crypto_fill_close_and_cash_reconcile(tmp_path):
    container = configured(tmp_path)
    genome = StrategyGenome(strategy_id="crypto-demo")

    def signal(action):
        return TradeSignal(
            symbol="BTC/USDT",
            action=action,
            confidence=0.8,
            reason="test",
            strategy_id=genome.strategy_id,
        )

    buy = container.execution_engine.execute(signal(SignalAction.BUY), 100000, genome)
    assert 0 < buy.quantity < 1
    sell = container.execution_engine.execute(signal(SignalAction.SELL), 102000, genome)
    assert sell.quantity == buy.quantity
    portfolio = container.storage.load_portfolio()
    assert portfolio.cash == pytest.approx(10000 + sell.realized_pnl, abs=0.001)
    assert portfolio.positions == {}
    container.close()


def test_spot_confirmation_requires_hour_current_at_decision_close():
    from project_invest.providers.base import MarketDataIntegrityError
    from project_invest.services.multi_timeframe import check_spot_confirmation

    close = datetime(2026, 5, 1, 15, tzinfo=timezone.utc)
    def bar(minutes):
        return candles(1)[0].model_copy(update={
            "timestamp": close - timedelta(minutes=minutes), "data_source": "binance_public_spot"})

    check_spot_confirmation(bar(15), "15m", bar(60), "1h")
    check_spot_confirmation(bar(30), "15m", bar(120), "1h")
    with pytest.raises(MarketDataIntegrityError):
        check_spot_confirmation(bar(30), "15m", bar(60), "1h")
    with pytest.raises(MarketDataIntegrityError):
        check_spot_confirmation(bar(15), "15m", bar(120), "1h")


@pytest.mark.parametrize("finalist_only", [False, True])
def test_automatic_crypto_worker_fills_with_one_unavailable_pair(tmp_path, monkeypatch, capsys, finalist_only):
    from project_invest.domain.models import BacktestMetrics, ResearchCycleReport, StrategyFamily, SymbolResearchResult, ExecutionOrder
    from project_invest.services.worker import BackgroundTradingWorker

    container = configured(tmp_path, trading_interval="15m", confirmation_intervals=["1h"])
    lab = container.trading_lab
    now = datetime.now(timezone.utc)
    evolution = lab._fallback_evolution("BTC/USDT")
    candidate = evolution.champion.model_copy(deep=True)
    candidate.genome.strategy_id = "tested-finalist"
    candidate.genome.family = StrategyFamily.AROON if finalist_only else StrategyFamily.DONCHIAN
    candidate.validation_metrics = BacktestMetrics(trades=50, win_rate=.7, profit_factor=2, total_return=.08,
        sharpe_ratio=1.2, max_drawdown=.03, final_equity=10800)
    candidate.metrics = candidate.validation_metrics
    candidate.robustness_score = 1
    evolution.family_finalists = [candidate]
    if not finalist_only:
        evolution.champion = candidate
        evolution.leaderboard = [candidate]
    else:
        # Both pass promotion. The higher-ranked reversion strategy holds in this uptrend.
        idle = candidate.model_copy(deep=True)
        idle.genome.strategy_id = "higher-ranked-hold"
        idle.genome.family = StrategyFamily.BOLLINGER
        idle.score = candidate.score + 10
        evolution.champion = idle
        evolution.leaderboard = [idle]
    # A saved research fixture and deterministic prices, with production signal, risk and execution gates.
    research_order = ExecutionOrder(mode="paper", symbol="BTC/USDT", action="HOLD", status="SKIPPED",
        quantity=0, requested_price=0, fill_price=0, fee_paid=0, note="Research", strategy_id=candidate.genome.strategy_id)
    research = ResearchCycleReport(started_at=now, finished_at=now, provider="mock", interval="15m",
        symbols=["BTC/USDT"], portfolio=container.execution_engine.get_portfolio(),
        results=[SymbolResearchResult(symbol="BTC/USDT", candles_collected=100, feature_rows=100,
                                      evolution=evolution, latest_order=research_order)])
    container.storage.save_latest_report(research, stream="research")
    exit_bar = False

    async def ingest(symbol, interval, lookback):
        if symbol == "ETH/USDT":
            if finalist_only:
                return "mock", []
            raise MarketDataProviderError("Fixture feed unavailable")
        step = timedelta(minutes=15 if interval == "15m" else 60)
        rows = []
        for i in range(101 if exit_bar else 100):
            price = 90000 + 100*i if i < 100 else 115000
            rows.append(Candle(symbol=symbol, timestamp=now-(101-i)*step, open=price, low=price-1,
                high=price+1, close=price, data_source="mock", volume=10))
        return "mock", rows

    monkeypatch.setattr(lab.ingestion, "ingest_symbol", ingest)

    async def scenario():
        checked_exit = asyncio.Event()
        run_cycle = lab.run_cycle

        async def advance_feed(symbols):
            nonlocal exit_bar
            report = await run_cycle(symbols)
            if exit_bar:
                checked_exit.set()
            exit_bar = True
            return report

        monkeypatch.setattr(lab, "run_cycle", advance_feed)
        worker = BackgroundTradingWorker(lab, 60, ["ETH/USDT", "BTC/USDT"], status_repository=container.storage)
        worker.interval_seconds = .05
        await worker.start()
        try:
            await asyncio.wait_for(checked_exit.wait(), timeout=60)
        finally:
            await worker.stop()

    try:
        # A previously current bar expires during confirmation, even if the
        # hourly trend itself remains valid across this quarter-hour boundary.
        boundary = now.replace(minute=15, second=0, microsecond=0)
        clock = [boundary - timedelta(seconds=1)]
        async def delayed(symbol, interval, lookback):
            step = timedelta(minutes=15 if interval == "15m" else 60)
            if interval == "1h":
                clock[0] = boundary
            _, history = await ingest(symbol, interval, lookback)
            return "binance_public_spot", [bar.model_copy(update={
                "timestamp": boundary - timedelta(minutes=15) - step * (100 - i),
                "data_source": "binance_public_spot"}) for i, bar in enumerate(history)]

        with monkeypatch.context() as during:
            during.setattr("project_invest.services.trading_lab.utc_now", lambda: clock[0])
            during.setattr(lab.ingestion, "ingest_symbol", delayed)
            expired = asyncio.run(lab.run_cycle(["BTC/USDT"]))
            assert "Another spot candle" in expired.results[0].latest_order.note
            assert not container.storage.load_trades()

        with monkeypatch.context() as stale:
            stale.setattr(lab, "research_max_age_seconds", 8 * 3600)
            old = research.model_copy(update={"finished_at": now-timedelta(hours=12)})
            original_load = lab.report_repository.load_latest_report
            stale.setattr(lab.report_repository, "load_latest_report",
                          lambda stream: old if stream == "research" else original_load(stream=stream))
            deferred = asyncio.run(lab.run_cycle(["BTC/USDT"]))
            assert "research expired" in deferred.results[0].latest_order.note
            assert deferred.research_snapshot_id is None
            assert not container.storage.load_trades()

        asyncio.run(scenario())
        orders = container.storage.load_trades()
        assert [o.action.value for o in orders] == ["BUY", "SELL"]
        assert 0 < orders[0].quantity == orders[1].quantity < 1
        assert [o.requested_price for o in orders] == [99900,115000]
        assert all(o.candle_source == "mock" and o.candle_interval == "15m" and o.candle_at for o in orders)
        assert orders[0].fill_price > orders[0].requested_price
        assert orders[1].fill_price < orders[1].requested_price
        assert all(order.strategy_family == candidate.genome.family for order in orders)
        historical = orders[0].model_dump(exclude={"candle_source","candle_interval"})
        assert ExecutionOrder.model_validate(historical).candle_source is None
        historical.update(status="SKIPPED",quantity=0,fill_price=historical["requested_price"])
        assert ExecutionOrder.model_validate(historical).fill_price is None
        assert container.storage.load_trade_memory()[0].exit_trade_id == orders[1].trade_id
        assert "ETH/USDT" in container.storage.load_latest_report(stream="trading").symbol_data_errors
        assert "PAPER FILL BUY" in capsys.readouterr().out
    finally:
        container.close()


def candles(count=360):
    now = datetime.now(timezone.utc)
    return [
        Candle(
            symbol="BTC/USDT",
            timestamp=now - timedelta(minutes=15 * (count - i)),
            open=100000 + 100 * i + 3000 * math.sin(i / 12),
            high=100001 + 100 * i + 3000 * math.sin(i / 12),
            low=99999 + 100 * i + 3000 * math.sin(i / 12),
            close=100000 + 100 * i + 3000 * math.sin(i / 12),
            volume=100,
            data_source="mock",
        )
        for i in range(count)
    ]


def test_catalog_families_execute_and_backtest_fractional_positions(tmp_path):
    container = configured(tmp_path)
    rows = candles()
    assert len({genome.family for genome in catalog_genomes()}) == 12
    for genome in catalog_genomes():
        assert (
            container.signal_engine.generate_signal(genome, rows).symbol == "BTC/USDT"
        )
    result = container.backtester.run("BTC/USDT", rows, catalog_genomes()[0], 10000)
    assert result.trades and all(0 < trade.quantity < 1 for trade in result.trades)
    container.close()


def test_paper_check_explains_when_research_has_no_validated_candidate(tmp_path, monkeypatch):
    container = configured(tmp_path, trading_interval="15m")
    lab = container.trading_lab
    rows = candles(100)

    async def ingest(symbol, interval, lookback):
        return "mock", rows

    monkeypatch.setattr(lab.ingestion, "ingest_symbol", ingest)
    try:
        bootstrap = asyncio.run(lab.run_cycle(["BTC/USDT"]))
        container.storage.save_latest_report(bootstrap, stream="research")
        checked = asyncio.run(lab.run_cycle(["BTC/USDT"]))
        assert "0 of 1 approved" in checked.results[0].latest_order.note
        assert "Walk-forward validation is missing" in checked.results[0].latest_order.note
        assert not container.storage.load_trades()
    finally:
        container.close()


def test_full_cpu_respects_scheduler(monkeypatch):
    monkeypatch.setenv("SLURM_CPUS_PER_TASK", "2")
    assert 1 <= allocated_cpus() <= 2


def test_crypto_parallel_profile_keeps_enough_new_trials_per_generation(monkeypatch, tmp_path):
    monkeypatch.setattr("project_invest.profiles.allocated_cpus", lambda: 48)
    env = profile_environment("crypto", "full-cpu", tmp_path)
    assert int(env["PROJECT_INVEST_RESEARCH_PROCESSES"]) == 48
    population = int(env["PROJECT_INVEST_POPULATION_SIZE"])
    assert population - population // 4 >= 48


@pytest.mark.parametrize("gpu_ok", [True, False])
def test_auto_uses_available_research_hardware(monkeypatch, tmp_path, gpu_ok):
    def probe():
        if gpu_ok:
            return {"device": "test CUDA device"}
        raise RuntimeError("unsupported CUDA driver")

    monkeypatch.setattr("project_invest.profiles.cuda_info", probe)
    monkeypatch.setattr("project_invest.profiles.allocated_cpus", lambda: 4)
    env = profile_environment("crypto", "auto", tmp_path)
    assert env["PROJECT_INVEST_COMPUTE_MODE"] == ("cuda" if gpu_ok else "full-cpu")
    assert env["PROJECT_INVEST_RESEARCH_PROCESSES"] == "4"
    if not gpu_ok:
        with pytest.raises(RuntimeError, match="unsupported CUDA driver"):
            profile_environment("crypto", "cuda", tmp_path)


def test_process_parallel_evolution_matches_serial_metrics(tmp_path):
    container = configured(tmp_path)
    rows = candles(160)
    engine = container.evolution_engine
    # Identical initial genomes: all catalog entries plus two fixed exploration seeds.
    seeds = [StrategyGenome(strategy_id="extra-one"), StrategyGenome(strategy_id="extra-two", long_window=30)]
    serial = engine.evolve("BTC/USDT", rows, seed_genomes=seeds)
    engine.processes = 2
    parallel = engine.evolve("BTC/USDT", rows, seed_genomes=seeds)
    assert serial.champion.score == parallel.champion.score
    assert serial.champion.validation_metrics == parallel.champion.validation_metrics
    container.close()


def test_local_launcher_signs_in_direct_research_page_visits(tmp_path, monkeypatch):
    import project_invest.api.app as api

    container = configured(tmp_path, api_auth_token="local-test-token",
                           job_executor_enabled=False, runtime_monitor_enabled=False)
    monkeypatch.setattr(api, "build_container", lambda _: container)
    monkeypatch.setenv("PROJECT_INVEST_AUTO_LOCAL_DASHBOARD_AUTH", "true")
    with TestClient(api.app) as client:
        for route in ("/atlas", "/research"):
            client.cookies.clear()
            page = client.get(route)
            assert page.status_code == 200 and "HttpOnly" in page.headers["set-cookie"]
            assert "local-test-token" not in page.text
            assert client.post("/api/atlas/equity", json={"symbol": "TCS.NS", "start": "2025-01-01",
                               "end": "2025-02-01"}).json()["detail"] == "LOCAL-LITE is disabled"


def test_remote_login_protects_reads_and_operations(tmp_path, monkeypatch):
    import project_invest.api.app as api

    container = configured(
        tmp_path,
        remote_auth_required=True,
        api_auth_token="remote-test-token",
        job_executor_enabled=False,
        runtime_monitor_enabled=False,
    )
    monkeypatch.setattr(api, "build_container", lambda _: container)
    monkeypatch.setenv("PROJECT_INVEST_AUTO_LOCAL_DASHBOARD_AUTH", "true")
    with TestClient(api.app, base_url="https://testserver") as client:
        assert client.get("/api/portfolio/summary").status_code == 401
        assert client.get("/", follow_redirects=False).status_code == 303
        assert (
            client.post(
                "/api/session", headers={"Authorization": "Bearer wrong"}
            ).status_code
            == 403
        )
        login = client.post(
            "/api/session", headers={"Authorization": "Bearer remote-test-token"}
        )
        assert (
            login.status_code == 200
            and "Secure" in login.headers["set-cookie"]
            and "HttpOnly" in login.headers["set-cookie"]
        )
        assert client.get("/api/portfolio/summary").status_code == 200
        assert "Remote session connected" in client.get("/").text
        assert 'id="token"' not in client.get("/").text
        assert client.get("/api/strategies/readiness").json()["symbols"] == []
        catalog = client.get("/api/strategies/catalog").json()
        assert len(catalog["algorithms"]) == 12 and len(catalog["strategies"]) == 360
        assert catalog["observations"] == {} and catalog["rounds"] == {}
        client.delete("/api/session")
        assert client.get("/api/portfolio/summary").status_code == 401


def test_missing_numpy_falls_back_in_auto_and_reports_repair_in_cuda(monkeypatch, tmp_path):
    import sys

    monkeypatch.setitem(sys.modules, "numpy", None)
    assert profile_environment("crypto", "auto", tmp_path)["PROJECT_INVEST_COMPUTE_MODE"] == "full-cpu"
    with pytest.raises(RuntimeError, match="NumPy.*restart"):
        profile_environment("crypto", "cuda", tmp_path)


def test_preflight_detects_a_broken_torch_numpy_bridge(monkeypatch):
    from types import SimpleNamespace

    def unavailable(_):
        raise RuntimeError("Numpy is not available")

    numpy = SimpleNamespace(array=lambda data, dtype: data, float64=float)
    torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True), from_numpy=unavailable)
    monkeypatch.setattr("project_invest.services.compute._tensor_packages", lambda: (numpy, torch))
    with pytest.raises(RuntimeError, match="PyTorch could not read NumPy arrays"):
        cuda_info()


def test_cuda_screen_agrees_with_cpu():
    torch = pytest.importorskip("torch")
    if not torch.cuda.is_available():
        pytest.skip("CUDA device not available")
    import numpy
    assert cuda_info()["numpy"] == numpy.__version__
    rows = candles(400)
    genomes = (
        catalog_genomes() * 30
    )  # Exercise chunking across the 128-candidate boundary.
    cpu = screen_candidates(rows, genomes, 3, 8, device="cpu")
    gpu = screen_candidates(rows, genomes, 3, 8, device="cuda")
    assert gpu == pytest.approx(cpu, abs=1e-7)


def test_spot_regime_screens_match_held_positions_on_decimal_prices():
    pytest.importorskip("torch")
    from statistics import fmean, pstdev
    from project_invest.services.strategy_catalog import intraday_regime_trials
    from project_invest.services.strategy_signals import StrategySignalEngine
    engine = StrategySignalEngine()
    rows = candles(1200)
    for i, bar in enumerate(rows):
        price = 2000 - i*.5 + 40*math.sin(i/15)
        bar.close, bar.high, bar.low, bar.open = price, price+.01, price-.01, price
    rules = intraday_regime_trials()
    expected = []
    for g in rules:
        pnl, held = [], 0
        for i in range(len(rows)-1):
            action = engine.generate_signal(g, rows[:i+1], bool(held)).action
            active = held if action == SignalAction.HOLD else int(action == SignalAction.BUY)
            pnl.append(active*(rows[i+1].close/rows[i].close-1) - abs(active-held)*.0011)
            held = active
        pnl[-1] -= held*.0011
        expected.append(fmean(pnl)/(pstdev(pnl)+1e-12))
    assert any(expected)
    assert screen_candidates(rows, rules, 3, 8, "cpu") == pytest.approx(expected)


def test_tensor_screens_match_signal_engine_entries_holds_and_exits():
    pytest.importorskip("torch")
    from statistics import fmean, pstdev
    from project_invest.services.strategy_signals import StrategySignalEngine
    engine = StrategySignalEngine()
    rows = candles(225)
    # Alternate where the close falls inside the observed range across regimes.
    rows = [b.model_copy(update={"low":b.close-(30 if i%40<20 else 1),
                                 "high":b.close+(1 if i%40<20 else 30)}) for i,b in enumerate(rows)]
    genomes = [g for page in range(6) for g in catalog_genomes(page)]
    expected = []
    for genome in genomes:
        pnl, previous = [], 0
        for i in range(len(rows)-1):
            action = engine.generate_signal(genome, rows[:i+1], has_position=bool(previous)).action
            active = previous if action == SignalAction.HOLD else int(action == SignalAction.BUY)
            pnl.append(active * (rows[i+1].close/rows[i].close-1) - abs(active-previous)*.0011)
            previous = active
        pnl[-1] -= previous * .0011
        if genome.entry_filter == "none":
            assert any(pnl)
        expected.append(fmean(pnl)/(pstdev(pnl)+1e-12))
    assert screen_candidates(rows,genomes,3,8,device="cpu") == pytest.approx(expected)


@pytest.mark.parametrize("outlier", [False, True])
def test_screen_respects_exact_moving_average_ties_on_decimal_ticks(outlier):
    pytest.importorskip("torch")
    from statistics import fmean, pstdev
    from project_invest.services.strategy_signals import StrategySignalEngine
    engine = StrategySignalEngine()
    prices = [128.31 + ((i * 7) % 11) / 100 for i in range(170)] + [128.37]*30 + [128.45,128.48,128.11]*10
    if outlier:
        prices[0] = 100000
    rows = [c.model_copy(update={"close": p}) for c,p in zip(candles(len(prices)), prices, strict=True)]
    genome = next(g for g in catalog_genomes() if g.family == "sma_cross")
    held, pnl = 0, []
    for i in range(len(rows)-1):
        action = engine.generate_signal(genome, rows[:i+1], has_position=bool(held)).action
        active = held if action == SignalAction.HOLD else int(action == SignalAction.BUY)
        pnl.append(active*(prices[i+1]/prices[i]-1) - abs(active-held)*.0011)
        held = active
    pnl[-1] -= held*.0011
    assert any(pnl)
    assert screen_candidates(rows, [genome], 3, 8, "cpu")[0] == pytest.approx(fmean(pnl)/(pstdev(pnl)+1e-12))


def test_screen_counts_exposure_starts_and_charges_final_exit():
    pytest.importorskip("torch")
    from statistics import fmean, pstdev

    rows = [b.model_copy(update={"close": 100 + i}) for i, b in enumerate(candles(100))]
    genome = next(g for g in catalog_genomes() if g.family == "roc")
    returns = [0. if i < genome.long_window else rows[i+1].close / rows[i].close - 1
               for i in range(len(rows)-1)]
    returns[genome.long_window] -= .0011
    returns[-1] -= .0011
    expected = fmean(returns)/(pstdev(returns)+1e-12)
    assert screen_candidates(rows, [genome], 3, 8, "cpu")[0] == pytest.approx(expected)
    allowed = [False]*len(rows)
    assert screen_candidates(rows, [genome], 3, 8, "cpu", entry_mask=allowed) == [0.]
    allowed[genome.long_window] = True
    assert screen_candidates(rows, [genome], 3, 8, "cpu", entry_mask=allowed)[0] == pytest.approx(expected)
    with pytest.raises(ValueError, match="Entry mask"):
        screen_candidates(rows, [genome], 3, 8, "cpu", entry_mask=allowed[1:])
    supported = screen_candidates(rows, [genome], 3, 8, "cpu", min_entries=20)[0]
    assert supported == pytest.approx(expected - .95 * (expected + .1))


def test_breakout_screen_has_no_exposure_without_observed_volume():
    pytest.importorskip("torch")
    rows = candles(110)
    genome = next(g for g in catalog_genomes() if g.family.value == "breakout")
    assert screen_candidates(rows, [genome], 3, 8, device="cpu")[0] != 0
    rows = [bar.model_copy(update={"volume": 0}) for bar in rows]
    assert screen_candidates(rows, [genome], 3, 8, device="cpu") == [0]


def test_bollinger_screen_preserves_small_price_variation_and_candidate_order():
    pytest.importorskip("torch")
    from statistics import fmean, pstdev
    rows = candles(144)
    prices = [1e9 + (0.04 if i % 17 == 0 else -0.20 if i % 19 == 0 else 0.01) for i in range(len(rows))]
    rows = [bar.model_copy(update={"open":p, "high":p+.01, "low":p-.01, "close":p})
            for bar,p in zip(rows, prices, strict=True)]
    genomes = catalog_genomes()
    bollinger = next(g for g in genomes if g.family.value == "bollinger")
    previous, returns = 0, []
    for i in range(len(prices)-1):
        window = prices[max(0,i-bollinger.long_window+1):i+1]
        active = int(i >= max(bollinger.long_window, 14) and
                     prices[i] < (fmean(window) if previous else fmean(window) - 2*pstdev(window)))
        returns.append(active*(prices[i+1]/prices[i]-1) - abs(active-previous)*.0011)
        previous = active
    returns[-1] -= previous * .0011
    assert any(returns)
    single = screen_candidates(rows, genomes, 3, 8, device="cpu")
    assert single[genomes.index(bollinger)] == pytest.approx(fmean(returns)/(pstdev(returns)+1e-12))
    batch = [bollinger]*257 + list(reversed(genomes)) + genomes
    assert screen_candidates(rows, batch, 3, 8, device="cpu") == pytest.approx(
        [single[genomes.index(bollinger)]]*257 + list(reversed(single)) + single)


def test_cuda_evolution_runs_cpu_validation_after_screening(tmp_path):
    torch = pytest.importorskip("torch")
    if not torch.cuda.is_available():
        pytest.skip("CUDA device not available")
    container = configured(tmp_path, compute_mode="cuda", research_processes=2)
    container.evolution_engine.population_size = len(catalog_genomes()) + 2
    report = container.evolution_engine.evolve(
        "BTC/USDT",
        candles(1200),
        seed_genomes=[StrategyGenome(strategy_id="learned-seed")],
    )
    assert (
        len(report.leaderboard) == 5 and report.champion.validation_metrics is not None
    )
    container.close()


def test_duplicate_bollinger_rules_free_slots_for_distinct_trials(tmp_path):
    from project_invest.services.strategy_evolution import trading_rule

    container = configured(tmp_path)
    try:
        engine = container.evolution_engine
        original = next(g for g in catalog_genomes() if g.family == "bollinger")
        clones = [original.model_copy(update={"strategy_id": str(i), "momentum_threshold": i/1000,
                                             "risk_fraction": (i+1)/100}) for i in range(8)]
        population = engine._build_initial_population([original, *clones], None)
        assert population[0] == original
        assert len(set(map(trading_rule, population))) == engine.population_size
        assert trading_rule(original) != trading_rule(original.model_copy(update={"long_window": 35}))
    finally:
        container.close()


def test_small_validation_samples_do_not_get_full_ranking_credit(tmp_path, monkeypatch):
    from project_invest.domain.models import BacktestMetrics

    container = configured(tmp_path)
    try:
        engine = container.evolution_engine
        rows = candles(300)
        metric = BacktestMetrics(trades=20, win_rate=1, profit_factor=None, gross_profit=100, gross_loss=0, total_return=.01,
                                 sharpe_ratio=2, max_drawdown=.005, final_equity=10100)
        monkeypatch.setattr(engine.backtester, "run_walk_forward", lambda *args: metric)
        supported = engine._evaluate("BTC/USDT", rows, catalog_genomes()[0])
        metric = metric.model_copy(update={"trades": 1})
        lucky = engine._evaluate("BTC/USDT", rows, catalog_genomes()[0])
        assert lucky.score < supported.score
        assert lucky.validation_metrics == metric
        assert not engine.promotion_gate.assess(lucky).approved
    finally:
        container.close()


def test_each_family_keeps_its_best_trial_across_generations(tmp_path, monkeypatch):
    container = configured(tmp_path)
    engine = container.evolution_engine
    engine.generations = 3
    evaluate = engine._evaluate
    seen = []
    def record(*args):
        result = evaluate(*args)
        seen.append(result)
        return result
    monkeypatch.setattr(engine, "_evaluate", record)
    report = engine.evolve("BTC/USDT", candles(300))
    elite_count = max(2, engine.population_size // 4)
    assert len(seen) == engine.population_size * 3 - 2 * elite_count
    assert len({item.genome.strategy_id for item in seen}) == len(seen)
    from project_invest.services.strategy_evolution import trading_rule
    assert len({trading_rule(item.genome) for item in seen}) == len(seen)
    assert report.champion.score == max(item.score for item in seen)
    assert {c.genome.family for c in report.family_finalists} == {g.family for g in catalog_genomes()}
    for finalist in report.family_finalists:
        assert finalist.score == max(c.score for c in seen if c.genome.family == finalist.genome.family)
    assert len(report.leaderboard) == 5
    container.close()


def test_intraday_breeding_is_blind_to_validation_holdout_and_prior_ranks(tmp_path, monkeypatch):
    from project_invest.services.strategy_evolution import trading_rule

    container = configured(tmp_path)
    engine = container.evolution_engine
    engine.crypto_intraday = True
    engine.generations = 3
    rows = candles(1600)
    cutoff = engine._common_training_end(len(rows))
    assert cutoff == 640
    assert engine._common_training_end(35040) == 14016
    changed = rows[:cutoff] + [
        bar.model_copy(update=dict(open=90000, high=90001, low=89999, close=90000))
        for bar in rows[cutoff:]
    ]
    fit, evaluate = engine._fit, engine._evaluate
    trained, checked = [], []

    def record_fit(symbol, bars, g):
        assert not checked
        trained.append(trading_rule(g))
        return fit(symbol, bars, g)

    def record_check(symbol, bars, g):
        checked.append(trading_rule(g))
        return evaluate(symbol, bars, g)

    monkeypatch.setattr(engine, "_fit", record_fit)
    monkeypatch.setattr(engine, "_evaluate", record_check)
    seed = StrategyGenome(strategy_id="prior-rank", short_window=5, long_window=41, stop_loss_pct=.068)
    try:
        state = engine.random.getstate()
        first = engine.evolve("BTC/USDT", rows, seed_genomes=[seed])
        assert trading_rule(seed) not in trained
        assert checked.count(trading_rule(seed)) == 1
        assert len(checked) == len(set(checked))
        assert len(trained) == 2 * engine.population_size - engine.population_size // 4
        assert [item.genome for item in first.catalog_trials] == catalog_genomes()
        original = [rule for rule in checked if rule != trading_rule(seed)]
        parents = trained.copy()
        checked.clear()
        trained.clear()
        engine.random.setstate(state)
        second = engine.evolve("BTC/USDT", changed)
        assert parents == trained and original == checked
        assert first.catalog_trials[0].validation_metrics != second.catalog_trials[0].validation_metrics
    finally:
        container.close()


def test_evolution_validates_through_the_last_development_bar(tmp_path, monkeypatch):
    container = configured(tmp_path)
    try:
        engine = container.evolution_engine
        rows = candles(1216)
        genome = catalog_genomes()[0]
        seen = []
        simulate = engine.backtester._simulate
        def record(symbol, bars, genome, cash, curve, trades, *args, **kwargs):
            if kwargs.get("trade_start_index") is not None:
                seen.extend(b.timestamp for b in bars[kwargs["trade_start_index"]:])
            return simulate(symbol, bars, genome, cash, curve, trades, *args, **kwargs)
        monkeypatch.setattr(engine.backtester, "_simulate", record)
        engine._evaluate("BTC/USDT", rows, genome)
        start = engine.backtester.initial_training_count(len(rows), genome)
        stop = len(engine.backtester.development_slice(rows, genome))
        assert seen == [b.timestamp for b in rows[start:stop]]
    finally:
        container.close()


def test_candidate_generation_uses_only_training_regime(tmp_path, monkeypatch):
    from project_invest.domain.models import MarketRegime
    container = configured(tmp_path)
    try:
        lab = container.research_lab
        rows = candles(360)
        lab.multi_timeframe_gate = None
        async def ingest(*args):
            return "mock", rows
        monkeypatch.setattr(lab.ingestion, "ingest_symbol", ingest)
        def detect(bars):
            if bars == rows:
                return MarketRegime.TRENDING
            assert bars == rows[:120]
            return MarketRegime.SIDEWAYS
        monkeypatch.setattr(lab.market_regime_detector, "detect", detect)
        evolve = lab.evolution_engine.evolve
        def check(*args, **kwargs):
            assert kwargs["market_regime"] == MarketRegime.SIDEWAYS
            return evolve(*args, **kwargs)
        monkeypatch.setattr(lab.evolution_engine, "evolve", check)
        report = asyncio.run(lab.run_cycle(["BTC/USDT"]))
        assert report.results[0].evolution.market_regime == MarketRegime.TRENDING
    finally:
        container.close()


def test_previous_paper_rule_survives_registry_cut_but_must_requalify(tmp_path, monkeypatch):
    from project_invest.domain.models import BacktestMetrics, StrategyEvaluation, StrategyRegistryEntry

    container = configured(tmp_path)
    try:
        lab = container.research_lab
        lab.multi_timeframe_gate = None
        engine = lab.evolution_engine
        engine.crypto_intraday = engine.promotion_gate.require_holdout = True
        rows = [bar.model_copy(update=dict(open=100, high=100, low=100, close=100)) for bar in candles(480)]

        async def ingest(*args):
            return "cache", rows

        monkeypatch.setattr(lab.ingestion, "ingest_symbol", ingest)
        previous = asyncio.run(lab.run_cycle(["BTC/USDT"]))
        assert previous.provider == "mock"
        metrics = BacktestMetrics(trades=50, win_rate=.7, profit_factor=2, total_return=.08,
                                  sharpe_ratio=1.2, max_drawdown=.03, final_equity=10800)
        def prior(name, length):
            g = StrategyGenome(strategy_id=name, long_window=length, stop_loss_pct=.062)
            return StrategyEvaluation(genome=g, metrics=metrics, validation_metrics=metrics,
                                      holdout_metrics=metrics, score=1.)
        eligible, rejected, retired = prior("eligible", 37), prior("rejected", 41), prior("retired", 48)
        rejected.holdout_metrics = metrics.model_copy(update={"total_return": -.01})
        previous.results[0].evolution.promotion_finalists = [eligible, rejected, retired]
        monkeypatch.setattr(lab.report_repository, "load_latest_report", lambda **kwargs: previous)
        monkeypatch.setattr(lab.strategy_registry_repository, "load_strategy_registry", lambda symbol: [
            StrategyRegistryEntry(symbol=symbol, genome=retired.genome, status="retired")])
        seen = {}
        evaluate = engine._evaluate
        def check(symbol, bars, genome):
            seen[genome.strategy_id] = result = evaluate(symbol, bars, genome)
            return result
        monkeypatch.setattr(engine, "_evaluate", check)
        current = asyncio.run(lab.run_cycle(["BTC/USDT"]))
        assert seen["eligible"].genome == eligible.genome
        assert seen["eligible"].validation_metrics.trades == 0
        assert "rejected" not in seen and "retired" not in seen
        assert not current.results[0].evolution.promotion_finalists
    finally:
        container.close()


def test_holdout_only_checks_frozen_finalists_without_changing_search(tmp_path, monkeypatch):
    from project_invest.domain.models import EvolutionReport, RuleExitStats
    container = configured(tmp_path)
    try:
        engine = container.evolution_engine
        engine.promotion_gate.require_holdout = True
        rows = candles(1200)
        evaluations = [engine._evaluate("BTC/USDT", rows, g) for g in catalog_genomes()[:2]]
        first, second = evaluations
        first.score, second.score = 2., 1.
        first.validation_metrics = first.metrics.model_copy(update={
            "trades": 40, "total_return": .01, "win_rate": .6, "profit_factor": 2., "sharpe_ratio": 1.,
            "rule_exits": RuleExitStats(trades=40, wins=24, gross_profit=200, gross_loss=100,
                                        largest_win=20, initial_capital=10000)})
        first.metrics = first.validation_metrics
        second.validation_metrics = None
        monkeypatch.setattr(engine, "_evaluate", lambda symbol, bars, g: next(e for e in evaluations if e.genome == g))
        calls = []
        run = engine.backtester.run
        def record(*args, **kwargs):
            calls.append((args[2].strategy_id, kwargs["trade_start_index"]))
            return run(*args, **kwargs)
        monkeypatch.setattr(engine.backtester, "run", record)
        report = engine._evolve_population("BTC/USDT", rows, [e.genome for e in evaluations], False, None, 2, [])
        assert calls == [(first.genome.strategy_id, 960)]
        saved = EvolutionReport.model_validate_json(report.model_dump_json())
        assert saved.champion.score == 2.
        assert saved.champion.holdout_metrics is not None
        assert saved.selection_candidates()[0].holdout_metrics == saved.catalog_trials[0].holdout_metrics
        assert saved.leaderboard[1].holdout_metrics is None
    finally:
        container.close()


def test_fixed_spot_trials_are_independent_of_breeding_and_survive_serialization(tmp_path):
    from project_invest.domain.models import EvolutionReport
    from project_invest.services.strategy_catalog import intraday_regime_trials
    container = configured(tmp_path)
    try:
        engine = container.evolution_engine
        rows = candles(1200)
        engine.crypto_intraday = True
        engine.promotion_gate.require_holdout = True
        fixed = intraday_regime_trials()
        report = engine.evolve("BTC/USDT", rows, seed_genomes=fixed)
        restored = EvolutionReport.model_validate_json(report.model_dump_json())
        assert [trial.genome for trial in restored.regime_trials] == fixed
        assert [trial.genome for trial in restored.catalog_trials] == catalog_genomes()
        for trial in restored.regime_trials:
            assert sum(t.genome.strategy_id == trial.genome.strategy_id for t in restored.selection_candidates()) == 1
            assert (trial.holdout_metrics is not None) == engine.promotion_gate.assess_validation(trial).approved
        assert not EvolutionReport.model_validate(report.model_dump(exclude={"regime_trials"})).regime_trials
        engine.crypto_intraday = False
        assert not engine.evolve("BTC/USDT", rows).regime_trials
    finally:
        container.close()


def test_readiness_explains_rejected_regime_trials(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import project_invest.api.app as api
    from project_invest.services.strategy_catalog import intraday_regime_trials
    container = configured(tmp_path)
    try:
        evolution = container.trading_lab._fallback_evolution("BTC/USDT")
        evolution.regime_trials = [evolution.champion.model_copy(update={"genome": g})
                                   for g in intraday_regime_trials()]
        report = SimpleNamespace(results=[SimpleNamespace(symbol="BTC/USDT", evolution=evolution)])
        monkeypatch.setattr(api, "get_container", lambda request: container)
        monkeypatch.setattr(container.storage, "load_latest_report", lambda stream: report)
        trials = api.strategy_readiness(None)["symbols"][0]["regime_trials"]
        assert len(trials) == 5
        assert sum(t["midpoint_exit"] for t in trials) == 1
        assert {t["condition"] for t in trials} == {"range_bound", "after_decline"}
        assert all(t["holdout_return"] is None and not t["eligible"] and t["reason"] for t in trials)
    finally:
        container.close()


def test_gpu_screen_never_sees_validation_or_final_holdout(tmp_path, monkeypatch):
    container = configured(tmp_path, compute_mode="cuda")
    engine = container.evolution_engine
    engine.population_size = len(catalog_genomes()) + 2
    seen = {}

    def screen(rows, genomes, *args, **kwargs):
        seen["rows"] = rows
        return [0.0] * len(genomes)

    def capture(symbol, rows, population, *args):
        seen["population"] = population

    monkeypatch.setattr("project_invest.services.compute.screen_candidates", screen)
    monkeypatch.setattr(engine, "_evolve_population", capture)
    rows = candles(1200)
    engine.evolve(
        "BTC/USDT", rows, seed_genomes=[catalog_genomes()[0], StrategyGenome(strategy_id="learned-seed")]
    )
    # 240 final-holdout bars removed, then the earliest fold starts halfway through development.
    assert seen["rows"] == rows[:480]
    assert "learned-seed" in [g.strategy_id for g in seen["population"]]
    container.close()


def test_hybrid_screen_excludes_only_short_history_candidates_and_overlaps_cpu(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from project_invest.domain.models import StrategyFamily
    from project_invest.services import strategy_evolution

    container = configured(tmp_path, compute_mode="cuda", research_processes=2)
    engine = container.evolution_engine
    rows = candles(300)
    short = StrategyGenome(family=StrategyFamily.ROC, short_window=4, long_window=10)
    long = StrategyGenome(family=StrategyFamily.MACD, short_window=40, long_window=90)
    assert engine.backtester.initial_training_count(len(rows), long) == 0
    started, screen_done = Event(), Event()
    evaluated = []
    generated = 0
    def candidate(regime):
        nonlocal generated
        generated += 1
        return (long if generated % 2 else short).model_copy(update={"strategy_id":f"trial-{generated}"})

    def evaluate(genome):
        started.set()
        assert screen_done.wait(10)
        evaluated.append(genome.strategy_id)
        return engine._evaluate("BTC/USDT", rows, genome)

    def screen(training, eligible, *args, **kwargs):
        assert started.wait(10)
        assert len(eligible) == engine.population_size * 8
        assert all(g.family == StrategyFamily.ROC for g in eligible)
        assert training == rows[:120]  # 300 minus 60 held out, then half for training.
        screen_done.set()
        return [0.0] * len(eligible)

    monkeypatch.setattr(engine, "_random_genome", candidate)
    monkeypatch.setattr(strategy_evolution, "ProcessPoolExecutor",
                        lambda max_workers, **kwargs: ThreadPoolExecutor(max_workers=max_workers))
    monkeypatch.setattr(strategy_evolution, "_evaluate_candidate", evaluate)
    monkeypatch.setattr("project_invest.services.compute.screen_candidates", screen)
    try:
        report = engine.evolve("BTC/USDT", rows)
        assert len(set(evaluated)) == len(evaluated) == engine.population_size
        assert [v.genome.strategy_id for v in report.catalog_trials] == [g.strategy_id for g in catalog_genomes()]
    finally:
        container.close()


@pytest.mark.parametrize("interrupt_report", [False, True])
def test_duplicate_candle_cannot_fill_twice(tmp_path, monkeypatch, interrupt_report):
    from types import SimpleNamespace

    container = configured(tmp_path)
    lab = container.trading_lab
    rows = candles()
    original = lab.report_repository.load_latest_report
    monkeypatch.setattr(
        lab.report_repository,
        "load_latest_report",
        lambda stream: (
            SimpleNamespace(
                results=[
                    SimpleNamespace(
                        symbol="BTC/USDT", evolution=lab._fallback_evolution("BTC/USDT")
                    )
                ]
            )
            if stream == "research"
            else original(stream)
        ),
    )

    async def ingest(*args):
        return "mock", rows

    monkeypatch.setattr(lab.ingestion, "ingest_symbol", ingest)
    monkeypatch.setattr(lab.promotion_gate, "apply", lambda selected, signal: signal)
    lab.multi_timeframe_gate = None
    lab.interval = "15m"
    monkeypatch.setattr(
        lab.signal_engine,
        "generate_signal",
        lambda genome, rows, has_position: TradeSignal(
            symbol="BTC/USDT",
            action=SignalAction.SELL if has_position else SignalAction.BUY,
            confidence=0.8,
            reason="test",
            strategy_id=genome.strategy_id,
        ),
    )
    save_report = lab.report_repository.save_latest_report
    if interrupt_report:

        def fail_report(*args, **kwargs):
            raise OSError("simulated stop after fill, before report")

        monkeypatch.setattr(lab.report_repository, "save_latest_report", fail_report)
        with pytest.raises(OSError):
            asyncio.run(lab.run_cycle())
        monkeypatch.setattr(lab.report_repository, "save_latest_report", save_report)
    else:
        first = asyncio.run(lab.run_cycle())
        assert first.results[0].latest_order.status.value == "FILLED"
    registry_after_fill = container.storage.load_strategy_registry("BTC/USDT")
    second = asyncio.run(lab.run_cycle())
    assert second.results[0].latest_order.status.value == "SKIPPED"
    assert container.storage.load_strategy_registry("BTC/USDT") == registry_after_fill
    assert len(container.storage.load_trades()) == 1
    container.close()
