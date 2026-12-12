import pytest
from pydantic import ValidationError

from project_invest.config import Settings


@pytest.mark.parametrize("overrides", [
    {"fee_bps": float("nan")},
    {"starting_capital": float("inf")},
    {"starting_capital": 0},
    {"order_slippage_bps": 10000},
    {"fee_bps": 10001},
    {"lookback_bars": 0},
    {"confirmation_lookback_bars": -1},
    {"trading_lookback_bars": 0},
    {"max_daily_loss": 1.1},
    {"max_drawdown": -0.1},
    {"confirmation_short_window": 30, "confirmation_long_window": 10},
    {"regime_low_vol_threshold": 0.1, "regime_high_vol_threshold": 0.01},
    {"min_validation_win_rate": 1.01},
    {"max_validation_drawdown": -0.1},
    {"sentiment_memory_min_records": 0},
    {"sentiment_memory_lookback": -1},
    {"local_lite_job_timeout_seconds": 0},
    {"storage_backend": "postgress"},
    {"base_currency": "ÜSD"},
    # Additional configuration boundaries.
])
def test_invalid_runtime_settings_fail_at_startup(overrides):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **overrides)
