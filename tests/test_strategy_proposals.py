from datetime import datetime, timedelta, timezone

from project_invest.domain.models import Candle, SignalAction, StrategyFamily, StrategyGenome
from project_invest.services.strategy_catalog import CATALOG_ROUNDS
from project_invest.services.strategy_evolution import StrategyEvolutionEngine, trading_rule
from project_invest.services.strategy_signals import StrategySignalEngine


def search(seed=42, crypto=True):
    return StrategyEvolutionEngine(None, StrategySignalEngine(), 20, 3, seed, 10000, crypto_intraday=crypto)


def test_proposals_depend_on_symbol_seed_and_unwrapped_round_only(monkeypatch):
    # Inspect the proposal stream before CPU or GPU scoring. Trial IDs are intentionally fresh.
    def propose(session, *_):
        return [trading_rule(session._random_genome()) for _ in range(32)]

    monkeypatch.setattr(StrategyEvolutionEngine, "_search", propose)
    original = search()
    first = original.evolve("SOL/USDT", [], catalog_round=1)
    assert first != original.evolve("ETH/USDT", [], catalog_round=1)
    assert first == original.evolve("SOL/USDT", [], catalog_round=1)
    assert first == search().evolve("SOL/USDT", [], catalog_round=1)
    assert first != search(43).evolve("SOL/USDT", [], catalog_round=1)
    assert first != search().evolve("SOL/USDT", [], catalog_round=1 + CATALOG_ROUNDS)
    other = search(crypto=False)
    assert other.evolve("TCS.NS", []) != other.evolve("TCS.NS", [])


def test_generated_crypto_breakouts_have_distinct_effective_volume_conditions(monkeypatch):
    engine = search()
    monkeypatch.setattr(engine, "_choose_family", lambda regime: StrategyFamily.BREAKOUT)
    params = {engine._random_genome().volume_confirmation for _ in range(32)}
    assert params == {1.4, 2.0}
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    bars = [Candle(symbol="SOL/USDT", timestamp=start+timedelta(minutes=i*15),
                   open=100, low=99, high=102, close=101 if i == 44 else 100,
                   volume=85 if i == 44 else 100) for i in range(45)]
    control, strict = [StrategyGenome(family=StrategyFamily.BREAKOUT, breakout_lookback=20,
                                      momentum_threshold=0, volume_confirmation=value)
                       for value in sorted(params)]
    assert trading_rule(control) != trading_rule(strict)
    signal = engine.signal_engine.generate_signal
    assert signal(control, bars, False).action == SignalAction.BUY
    assert signal(strict, bars, False).action == SignalAction.HOLD
    bars[-1].volume = 100
    assert signal(strict, bars, False).action == SignalAction.BUY
