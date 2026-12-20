"""Small output contracts shared by the local research router and its probes."""
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictObject(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class NumericCall(StrictObject):
    tool: Literal["sum", "mean", "min", "max"]
    args: list[int | float] = Field(min_length=1, max_length=32)


def parse_object(text, model):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("Ambiguous object")
        return obj

    return model.model_validate(json.loads(text, object_pairs_hook=unique))


SHORT_ANSWER = (
    "Answer with the requested value alone. No explanation, labels, Markdown or repeated instructions. "
    "For an excerpt use only facts explicitly given. When the requested fact is missing output only "
    "the user's missing-value marker. Do not guess or substitute a different metric."
)
CALL_INSTRUCTION = (
    "Transcribe the requested call as one JSON object with keys tool and args. "
    "Preserve the tool name, argument order and numbers. Do not calculate the result. "
    "No explanations or code fences."
)


async def short_answer(client, profile, prompt, *, call=False):
    if call:
        return await client.chat(profile, CALL_INSTRUCTION, prompt, 64, schema=NumericCall.model_json_schema())
    return await client.chat(profile, SHORT_ANSWER, prompt, 64)
