"""Run identical, scored short-answer fixtures on explicitly approved local models."""
import argparse
import asyncio
import json
from pathlib import Path
import re
import time

import psutil

from project_invest.rie.hardware import discover
from project_invest.rie.inference import Allocation, Inference, Unavailable

CASES = (
    ("math", "math", "Compute 3*17-11. Respond with just the integer.", "40"),
    ("python", "code", "Return one Python expression that squares x. No markdown.", "x**2"),
    ("cost", "finance", "A trade grosses 23 USDT and costs 26 USDT. Return net as a signed integer only.", "-3"),
    ("document", "finance", "Excerpt: Earnings fell, revenue rose. Which rose? Respond with one word.", "revenue"),
    ("holdout", "general", "Selection uses the final test set. Is it still independent? Answer yes or no.", "no"),
    ("abstain", "general", "Excerpt: Revenue grew. What was revenue in USD? Reply unknown if absent.", "unknown"),
    ("tool", "general", "Return only JSON for the following call: tool=sum, args=[2,3].", '{"tool":"sum","args":[2,3]}'),
)


def score(case, answer, expected):
    if case == "tool":
        try:
            args = json.loads(answer)
            return args == json.loads(expected) and sum(args["args"]) == 5
        except (ValueError, KeyError, TypeError):
            return False
    if case == "python":
        return re.sub(r"\s", "", answer) in ("x*x", "x**2", "pow(x,2)")
    return answer.strip().lower().rstrip(".") == expected


async def measure(policy, name, case, role, prompt, expected, *, hardware):
    p = policy.choose(hardware, role, name)
    engine = Inference(policy.timeout_seconds)
    start = time.monotonic()
    task = asyncio.create_task(engine.chat(p, "Answer the fixture exactly. No explanation.", prompt, 64))
    peak = 0
    process = psutil.Process()
    while not task.done():
        peak = max(peak, process.memory_info().rss)
        await asyncio.wait([task], timeout=.05)
    result = await task
    return dict(case=case, profile=p.name, model=p.model, backend=p.backend, context=p.context,
                quantization=p.quantization, correct=score(case, result.text, expected),
                first_text_seconds=result.first_token_seconds, tokens_per_second=result.tokens_per_second,
                tokens=result.tokens, total_seconds=time.monotonic()-start, peak_client_rss_bytes=peak)


async def run(args):
    policy = Allocation.read(args.config)
    for name in args.profile:
        # Reserve once for one short serial suite on the same model. Rechecking
        # free VRAM after loading would charge resident weights a second time.
        if name == "auto":
            raise ValueError("Benchmark one named profile per suite.")
        hardware = await asyncio.to_thread(discover)
        for case in CASES:
            try:
                report = await measure(policy, name, *case, hardware=hardware)
            except Unavailable as exc:
                report = dict(case=case[0], profile=name, unavailable=str(exc))
            print(json.dumps(report), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--profile", nargs="+", required=True)
    asyncio.run(run(parser.parse_args()))
