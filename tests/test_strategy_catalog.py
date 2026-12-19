from datetime import datetime, timedelta, timezone

import pytest

from project_invest.domain.models import Candle, EntryFilter, SignalAction, StrategyFamily, StrategyGenome
from project_invest.services.strategy_catalog import CATALOG_ROUNDS, catalog_entries, catalog_genomes
from project_invest.services.strategy_signals import StrategySignalEngine


def test_catalog_is_complete_balanced_and_normalization_preserves_every_variant():
    engine = StrategySignalEngine()
    catalog = catalog_entries()
    fingerprints = set()
    for round_index in range(CATALOG_ROUNDS):
        batch = catalog_genomes(round_index)
        assert {g.family for g in batch} == set(StrategyFamily)
        for g in batch:
            effective = engine.normalize_genome(g)
            fingerprints.add((effective.family,effective.long_window,effective.entry_filter))
    assert len(fingerprints) == len(catalog) == len({v["id"] for v in catalog}) == 360
    assert catalog_genomes(30) == catalog_genomes(0)
    assert {v["id"] for v in catalog} == {v["parameters"]["strategy_id"] for v in catalog}


@pytest.mark.parametrize("rule, updates", [
    (EntryFilter.ABOVE_VOLUME, {"volume":11}),
    (EntryFilter.EXPANDING_RANGE, {"high":12}),
    (EntryFilter.CONTRACTING_RANGE, {"low":9.5}),
    (EntryFilter.UPPER_CLOSE, {"close":10.5}),
    (EntryFilter.POSITIVE_CLOSE, {"close":10.5}),
])
def test_entry_confirmations_use_observations_and_strict_thresholds(rule, updates):
    first = Candle(symbol="BTC/USDT",timestamp=datetime.now(timezone.utc),open=10,low=9,high=11,
                   close=10,volume=10,data_source="fixture")
    rows = [first.model_copy(update={"timestamp":first.timestamp+timedelta(minutes=i)}) for i in range(21)]
    assert not StrategySignalEngine._entry_confirmed(rule,rows)
    rows[-1] = rows[-1].model_copy(update=updates)
    assert StrategySignalEngine._entry_confirmed(rule,rows)


def test_entry_filter_can_block_family_buy_without_blocking_exit():
    engine = StrategySignalEngine()
    now = datetime.now(timezone.utc)
    def trend(descending):
        prices = range(30,5,-1) if descending else range(6,31)
        return [Candle(symbol="ABC",timestamp=now+timedelta(minutes=i),open=p,high=p+1,low=p-1,
                       close=p,volume=10) for i,p in enumerate(prices)]
    filtered = StrategyGenome(family=StrategyFamily.AROON,short_window=4,long_window=10,entry_filter="above_volume")
    assert engine.generate_signal(filtered.model_copy(update={"entry_filter":EntryFilter.NONE}),trend(False)).action == SignalAction.BUY
    assert engine.generate_signal(filtered,trend(False)).action == SignalAction.HOLD
    assert engine.generate_signal(filtered,trend(True)[-11:],has_position=True).action == SignalAction.SELL


@pytest.mark.parametrize("rule,lag,last,expected", [
    (EntryFilter.AFTER_DECLINE, 288, 95.99, True),
    (EntryFilter.AFTER_DECLINE, 288, 96, False),
    (EntryFilter.RANGE_BOUND, 96, 98, True),
    (EntryFilter.RANGE_BOUND, 96, 102, True),
    (EntryFilter.RANGE_BOUND, 96, 102.01, False),
])
def test_spot_regime_filters_use_only_trailing_closes(rule, lag, last, expected):
    engine = StrategySignalEngine()
    genome = StrategyGenome(entry_filter=rule)
    assert engine.required_bars(genome) == lag + 1
    first = Candle(symbol="BTC/USDT", timestamp=datetime.now(timezone.utc),
                   open=100, close=100, low=90, high=110, volume=10)
    rows = [first.model_copy(update={"timestamp":first.timestamp+timedelta(minutes=15*i)}) for i in range(lag+1)]
    rows[-1].close = last
    assert not engine._entry_confirmed(rule, rows[1:])
    assert engine._entry_confirmed(rule, rows) is expected


def test_spot_filters_do_not_block_exits_on_short_histories():
    from project_invest.services.strategy_catalog import intraday_regime_trials
    engine = StrategySignalEngine()
    rules = intraday_regime_trials()
    assert len(set(g.strategy_id for g in rules)) == 4
    g = rules[1]
    first = Candle(symbol="BTC/USDT", timestamp=datetime.now(timezone.utc),
                   open=100, close=100, low=99, high=101, volume=10)
    rows = [first] * 96 + [first.model_copy(update={"low":90,"close":90})]
    assert engine.generate_signal(g, rows, has_position=True).action == SignalAction.SELL
