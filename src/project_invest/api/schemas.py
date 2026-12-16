from __future__ import annotations

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, model_validator
from typing import Annotated, Literal


class ResearchRunRequest(BaseModel, extra="forbid"):
    symbols: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]] | None = Field(default=None, min_length=1)


class ResearchJobRequest(ResearchRunRequest):
    purpose: str = Field(default="On-demand research cycle", max_length=240)
    compute_mode: Literal['cpu', 'full-cpu', 'cuda'] | None = None



class TargetQuery(BaseModel, extra="forbid"):
    mode: Literal["touch", "close"] = "touch"
    symbol: Literal["BTC/USDT", "ETH/USDT", "SOL/USDT"]
    minutes: Literal["5", "15", "30", "60"] | None = None
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None
    target: float = Field(gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_window(self):
        if self.start_at is None and self.end_at is None and self.minutes is not None:
            return self
        if self.minutes is not None or self.start_at is None or self.end_at is None:
            raise ValueError("Choose a duration or both start and end times.")
        if any(t.timestamp() % 60 for t in (self.start_at, self.end_at)):
            raise ValueError("Use whole minutes for the start and end.")
        if not 60 <= (self.end_at - self.start_at).total_seconds() <= 7200:
            raise ValueError("Choose a window of 1 to 120 minutes.")
        return self
