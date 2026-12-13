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
