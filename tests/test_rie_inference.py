import asyncio
import json
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from project_invest.rie.inference import Allocation, Inference, Profile, Unavailable


def policy():
    return Allocation.read(Path(__file__).parents[1] / "deploy/rie.example.toml")


def test_explicit_approval_limits_and_server_role():
    a = policy()
    hw = dict(scheduler=dict(job=None, clients=[]), limits=dict(cpu_upper_bound=4,
              ram_headroom_upper_bytes=8192*1024**2), gpu=dict(inventory=[], visibility_count=None))
    assert not a.eligible(hw)
    a.approved = True
    assert a.choose(hw, "code").name == "local"
    hw["limits"]["cpu_upper_bound"] = 1
    with pytest.raises(Unavailable):
        a.choose(hw, "code")
    hw["scheduler"]["job"] = "slurm"
    assert not a.eligible(hw)
    a.scope = "scheduler"
    a.vram_mib = 12288
    hw["gpu"]["inventory"] = [dict(free_mib=14000)]
    with pytest.raises(Unavailable):
        a.choose(hw, "math")
    hw["gpu"]["visibility_count"] = 1
    assert a.choose(hw, "math").name == "gpu"
    hw["limits"]["ram_headroom_upper_bytes"] = 0
    assert not a.eligible(hw)


@pytest.mark.parametrize("override", [dict(backend="llama.cpp-rpc"), dict(model="example:cloud"),
                                      dict(host="https://external"), dict(threads=0)])
def test_invalid_profile(override):
    with pytest.raises(ValidationError):
        Profile.model_validate(policy().profiles[0].model_dump() | override)


@pytest.mark.parametrize("backend", ["ollama", "llama.cpp", "vllm", "openai", "llama.cpp-rpc"])
def test_local_chat_and_embedding(backend):
    def handler(req):
        assert req.url.host == "127.0.0.1"
        data = json.loads(req.content)
        if "input" in data:
            return httpx.Response(200, json={"embeddings": [[1., 0.]], "data": [{"embedding": [1., 0.]}]})
        if backend == "ollama":
            assert data["options"]["num_gpu"] == 0
            return httpx.Response(200, text='{"message":{"content":"ok"},"done":true,"eval_count":1}\n')
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
    p = Profile.model_validate(policy().profiles[0].model_dump() | dict(backend=backend,
            roles=["general", "embedding"], rpc_approved=True,
            device="gpu" if backend == "vllm" else "cpu", vram_mib=100 if backend == "vllm" else 0))
    client = Inference(5, httpx.MockTransport(handler))
    result = asyncio.run(client.chat(p, "system", "hi", 64))
    assert result.text == "ok" and result.seconds >= result.first_token_seconds
    assert asyncio.run(client.embed(p, "abc")) == [1., 0.]


@pytest.mark.parametrize("code", [200, 307, 500])
def test_redirect_truncation_and_errors_fail_closed(code):
    def handler(req):
        assert req.url.host == "127.0.0.1"
        return httpx.Response(code, headers={"location": "http://external"},
                              text='{"message":{"content":"private"}}\n')
    client = Inference(1, httpx.MockTransport(handler))
    with pytest.raises(Unavailable) as exc:
        asyncio.run(client.chat(policy().profiles[0], "s", "q", 40))
    assert "private" not in str(exc.value)
