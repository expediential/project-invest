import asyncio
import json
from pathlib import Path
import runpy

import httpx
import pytest

from project_invest.rie.contracts import NumericCall, cited_answer, parse_object, short_answer
from project_invest.rie.inference import Allocation, Inference, Unavailable

root = Path(__file__).resolve().parents[1]
bench = runpy.run_path(str(root / "scripts" / "benchmark_rie.py"))


@pytest.mark.parametrize("raw", ['{"tool":"sum","args":[true,3]}', '{"tool":"sum","args":[2,3],"extra":1}',
                                 '{"tool":"sum","args":[2,3],"tool":"sum"}', '{"tool":"sum","args":[NaN]}',
                                 '{"result":5}', '$_x', 'fenced {"tool":"sum","args":[2,3]}'])
def test_no_repair_or_execution(raw):
    with pytest.raises(ValueError):
        parse_object(raw, NumericCall)
    assert not bench["score"]("tool", raw, bench["CASES"][-1][-1])


def test_strict_original_score_and_alternate_inputs():
    score = bench["score"]
    assert not score("abstain", "Reply unknown if absent.", "unknown")
    assert not score("tool", '{"tool":"sum","args":[3,2]}', bench["CASES"][-1][-1])
    for _, _, _, expected in bench["TRANSFER"][-2:]:
        assert score("tool", expected, expected)
        assert not score("tool", bench["CASES"][-1][-1], expected)


def test_source_quote_and_value_must_both_match():
    document = "Earnings fell. Revenue reached 32 USD."
    match = dict(status="found", value="32 USD", quote="Revenue reached 32 USD.")
    assert cited_answer(json.dumps(match), document).value == "32 USD"
    assert cited_answer(json.dumps(match | {"status":"unknown"}), document) is None
    for override in ({"value":"99 USD"}, {"quote":"Earnings fell."}, {"quote":"32 USD revenue."}):
        with pytest.raises(ValueError):
            cited_answer(json.dumps(match | override), document)


@pytest.mark.parametrize("backend", ["ollama", "openai"])
def test_schema_without_solutions(backend):
    profile = Allocation.read(root / "deploy/rie.example.toml").profiles[0]
    profile.backend = backend

    def handler(req):
        data = json.loads(req.content)
        assert "sum" not in data["messages"][0]["content"]
        schema = data["format"] if backend == "ollama" else data["response_format"]["json_schema"]["schema"]
        assert schema["properties"]["tool"]["enum"] == ["sum", "mean", "min", "max"]
        assert "example" not in str(schema)
        if backend == "ollama":
            return httpx.Response(200, text='{"message":{"content":"{}"},"done":true,"done_reason":"length"}\n')
        return httpx.Response(200, text='data: {"choices":[{"finish_reason":"length","delta":{"content":"{}"}}]}\n')
    with pytest.raises(Unavailable):
        asyncio.run(short_answer(Inference(5, httpx.MockTransport(handler)), profile, "form a call", call=True))
