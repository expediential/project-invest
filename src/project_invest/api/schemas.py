from __future__ import annotations

from pydantic import BaseModel, Field
from typing import Literal


class ResearchRunRequest(BaseModel):
    symbols: list[str] | None = None


class ResearchJobRequest(BaseModel):
    symbols: list[str] | None = None
    purpose: str = Field(default="On-demand research cycle", max_length=240)
    compute_mode: Literal['cpu', 'full-cpu', 'cuda'] | None = None

