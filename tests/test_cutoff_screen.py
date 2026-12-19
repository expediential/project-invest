"""Training screens must not award credit for a liquidation at the data cutoff."""

from datetime import datetime, timedelta, timezone
from statistics import fmean, pstdev

import pytest

from project_invest.domain.models import Candle, StrategyFamily, StrategyGenome
from project_invest.services.compute import screen_candidates


ROC = StrategyGenome(family=StrategyFamily.ROC, short_window=3, long_window=5)
# First buy at index 5. The last close drops below the close five bars ago,
# triggering a genuine sell that still leaves a gain after both fees.
CLOSED = [100] * 5 + [101, 103, 104, 105, 106, 107, 108, 109, 110, 111, 105]


def bars(prices):
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    return [Candle(symbol="TEST", timestamp=start + timedelta(minutes=15 * i),
                   open=p, high=p, low=p, close=p, volume=10, data_source="mock")
            for i, p in enumerate(prices)]


def screen(prices, *, minimum=0, mask=None, strict=True):
    pytest.importorskip("torch")
    return screen_candidates(bars(prices), [ROC], 3, 8, "cpu", minimum, mask,
                             require_rule_exits=strict)[0]


def test_unfinished_gain_provides_neither_score_nor_sample_support():
    prices = [100] * 5 + [101, 103, 105, 107, 109, 111, 113]
    assert screen(prices, strict=False) > 0
    assert screen(prices) == 0
    assert screen(prices, minimum=1) == pytest.approx(-len(prices) ** -.5)


def test_unfinished_loss_keeps_downside_and_liquidation_cost():
    prices = [100] * 5 + [115, 113, 112, 110, 109]
    inclusive = screen(prices, strict=False)
    assert inclusive < 0
    assert screen(prices) == pytest.approx(inclusive)
    assert screen(prices, minimum=1) == pytest.approx(inclusive - len(prices) ** -.5)


def test_sell_on_final_bar_counts_even_when_entries_are_masked():
    allowed = [i == 5 for i in range(len(CLOSED))]
    inclusive = screen(CLOSED, strict=False)
    assert inclusive > 0
    assert screen(CLOSED, minimum=1, mask=allowed) == pytest.approx(inclusive)


def test_only_unfinished_run_is_removed_from_score_and_count():
    prices = CLOSED + [105] * 5 + [106, 108, 110, 112, 114, 116, 118]
    # Cash for all intervals outside the first trade, including the time
    # occupied by the second trade's repeated buy signals.
    net = [0.] * (len(prices) - 1)
    for i in range(5, len(CLOSED) - 1):
        net[i] = prices[i+1] / prices[i] - 1
    net[5] -= .0011
    net[len(CLOSED) - 1] -= .0011
    closed_score = fmean(net) / (pstdev(net) + 1e-12)
    assert screen(prices, strict=False) > closed_score > 0
    assert screen(prices, minimum=2) == pytest.approx(closed_score - .5 * (closed_score + len(prices) ** -.5))


def test_cuda_matches_cpu_for_mixed_exit_states_and_batches():
    torch = pytest.importorskip("torch")
    if not torch.cuda.is_available():
        pytest.skip("CUDA device not available")
    # The 5-bar rule sells on the last close. The slower rule remains open.
    slow = ROC.model_copy(update={"long_window": 10})
    candidates = [ROC, slow] * 130
    rows = bars(CLOSED)
    cpu = screen_candidates(rows, candidates, 3, 8, "cpu", 1, require_rule_exits=True)
    assert cpu[0] > 0 > cpu[1]
    gpu = screen_candidates(rows, candidates, 3, 8, "cuda", 1, require_rule_exits=True)
    assert gpu == pytest.approx(cpu, abs=1e-7)
