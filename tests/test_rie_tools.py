from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import runpy

import pytest

from project_invest.domain.models import Candle

ROOT = Path(__file__).resolve().parents[1] / "scripts"


def test_breakout_volume_comparison_keeps_the_catalog_control_intact():
    replay = runpy.run_path(str(ROOT / "rie_replay.py"))
    for page in range(replay["CATALOG_ROUNDS"]):
        catalog = replay["catalog_genomes"](page)
        trials = replay["trials"]
        (i, control), (j, comparison) = trials(page, 0, len(catalog), True)
        assert i == j and control == catalog[i] and control.family.value == "breakout"
        assert control.volume_confirmation * .5 <= .7 and comparison.volume_confirmation * .5 == 1.
        assert control.strategy_id != comparison.strategy_id
        omit = {"strategy_id", "volume_confirmation"}
        assert control.model_dump(exclude=omit) == comparison.model_dump(exclude=omit)
        assert list(trials(page, i, i+1, False)) == [(i, control)]
        assert not list(trials(page, 0, i, True))


def test_risk_target_replay_preserves_index_and_excludes_multi_parameter_comparisons():
    replay = runpy.run_path(str(ROOT / "rie_replay.py"))
    cases = list(replay["trials"](24, 0, 1, False, True))
    assert [index for index, _ in cases] == [0, 0]
    original, candidate = [genome for _, genome in cases]
    assert original == replay["catalog_genomes"](24)[0]
    assert original.take_profit_pct > candidate.take_profit_pct == original.stop_loss_pct
    with pytest.raises(ValueError):
        list(replay["trials"](0, 0, 1, True, True))


def test_replay_rejects_foreign_and_future_bars():
    window = runpy.run_path(str(ROOT / "rie_replay.py"))["window"]
    end = datetime(2026, 5, 1, tzinfo=timezone.utc)
    bars = [Candle(symbol="SOL", timestamp=end+timedelta(minutes=i*15), open=1,
                   high=2, low=.5, close=1, volume=2, data_source="binance_public_spot")
            for i in (-1, 0, 1)]
    assert window(bars, "SOL", end, 2) == bars[:2]
    with pytest.raises(ValueError):
        window(bars, "BTC", end, 2)
    with pytest.raises(ValueError):
        window(bars, "SOL", end, 3)
    bars[1].close = float("nan")
    with pytest.raises(ValueError):
        window(bars, "SOL", end, 2)


def test_script_execution_requires_exact_review_and_local_image():
    review = runpy.run_path(str(ROOT / "rie_review.py"))
    with pytest.raises(ValueError):
        review["inspect_module"]("../config")
    assert review["inspect_module"]("risk")["definitions"]
    code = b"assert 2+2==4"
    digest = sha256(code).hexdigest()
    image = "sha256:" + "1"*64
    with pytest.raises(ValueError):
        review["checked_command"](image, code+b" ", digest)
    with pytest.raises(ValueError):
        review["checked_command"]("latest", code, digest)
    command = review["checked_command"](image, code, digest)
    assert {"--network=none", "--read-only", "--pull=never", "--memory=256m",
            "--timeout=10", "--cap-drop=all"}.issubset(command)


def test_benchmark_does_not_execute_model_text():
    score = runpy.run_path(str(ROOT / "benchmark_rie.py"))["score"]
    assert score("python", "x * x", "x**2")
    assert not score("python", "exit()", "x**2")
    assert score("tool", '{"args":[2,3],"tool":"sum"}', '{"tool":"sum","args":[2,3]}')
    assert not score("abstain", "20", "unknown")
