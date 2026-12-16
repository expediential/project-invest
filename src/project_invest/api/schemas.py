from __future__ import annotations

from pydantic import BaseModel, Field, StringConstraints
from typing import Annotated, Literal


class ResearchRunRequest(BaseModel, extra="forbid"):
    symbols: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]] | None = Field(default=None, min_length=1)


class ResearchJobRequest(ResearchRunRequest):
    purpose: str = Field(default="On-demand research cycle", max_length=240)
    compute_mode: Literal['cpu', 'full-cpu', 'cuda'] | None = None



class TargetQuery(BaseModel, extra="forbid"):
    mode: Literal["touch", "close"] = "touch"
    symbol: Literal["BTC/USDT", "ETH/USDT", "SOL/USDT"]
    minutes: Literal["5", "15", "30", "60"]
    target: float = Field(gt=0, allow_inf_nan=False)
