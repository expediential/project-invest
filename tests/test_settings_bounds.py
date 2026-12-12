import pytest
from pydantic import ValidationError

from project_invest.config import Settings


@pytest.mark.parametrize("overrides", [
    {"fee_bps": float("nan")},
    {"starting_capital": float("inf")},
    # Additional configuration boundaries.
])
def test_invalid_runtime_settings_fail_at_startup(overrides):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **overrides)
