"""Transport for pre-provisioned, private inference servers. No model installers."""
import asyncio
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import time
import tomllib
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .hardware import MIB

Role = Literal["general", "math", "code", "finance", "embedding", "classify"]


class Unavailable(Exception):
    """Safe to return to authorized users. Never include upstream response text."""


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    roles: list[Role] = Field(min_length=1)
    backend: Literal["ollama", "llama.cpp", "llama.cpp-rpc", "vllm", "openai"]
    model: str = Field(pattern=r"^[a-zA-Z0-9_./:-]{1,120}$")
    port: int = Field(ge=1024, le=65535)
    device: Literal["cpu", "gpu", "hybrid"]
    context: int = Field(default=4096, ge=1024, le=131072)
    threads: int = Field(default=1, ge=1, le=256)
    ram_mib: int = Field(gt=0)
    vram_mib: int = Field(default=0, ge=0)
    keep_seconds: int = Field(default=0, ge=0, le=1800)
    quantization: str = Field(default="server-managed", max_length=50)
    rpc_approved: bool = False
    token_env: str | None = Field(default=None, pattern=r"^RIE_BACKEND_[A-Z0-9_]+$")

    @model_validator(mode="after")
    def check(self):
        if self.backend == "llama.cpp-rpc" and not self.rpc_approved:
            raise ValueError("Explicit RPC approval required")
        if (self.device == "cpu") != (self.vram_mib == 0):
            raise ValueError("Provide VRAM only for GPU and hybrid profiles")
        if self.backend == "vllm" and self.device == "cpu":
            raise ValueError("vLLM deployment requires an approved GPU here")
        if "cloud" in self.model.lower() or ".." in self.model:
            raise ValueError("Local models only")
        return self


class Allocation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: bool = False
    scope: Literal["workstation", "scheduler"] = "workstation"
    cpus: int = Field(default=1, ge=1, le=256)
    ram_mib: int = Field(default=0, ge=0)
    vram_mib: int = Field(default=0, ge=0)
    quota_mib: int = Field(default=0, ge=0)
    timeout_seconds: int = Field(default=90, ge=5, le=600)
    retention_days: int = Field(default=30, ge=1, le=365)
    profiles: list[Profile] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def unique(self):
        if len({p.name for p in self.profiles}) != len(self.profiles):
            raise ValueError("Use unique profile names")
        return self

    @classmethod
    def read(cls, path: Path):
        return cls.model_validate(tomllib.loads(path.read_text(encoding="utf-8-sig")))

    def eligible(self, hardware):
        job = hardware["scheduler"]["job"]
        if not self.approved or (self.scope == "scheduler") != bool(job):
            return []
        if not job and hardware["scheduler"]["clients"]:
            return []
        limits = hardware["limits"]
        ram = min(self.ram_mib, limits["ram_headroom_upper_bytes"] // MIB)
        cpu = min(self.cpus, limits["cpu_upper_bound"])
        gpu = hardware["gpu"]
        # Never map scheduler indexes to physical devices by guessing their order.
        devices = gpu["inventory"]
        free = 0
        if len(devices) == 1 and gpu["visibility_count"] in (1, None):
            if not job or gpu["visibility_count"] == 1:
                free = devices[0]["free_mib"] or 0
        return [p for p in self.profiles if p.ram_mib <= ram and p.threads <= cpu
                and p.vram_mib <= min(self.vram_mib, free)]

    def choose(self, hardware, role, selection="auto"):
        for profile in self.eligible(hardware):
            if role in profile.roles and selection in ("auto", profile.name):
                return profile
        raise Unavailable("No approved profile fits this task and the current allocation.")


@dataclass(frozen=True)
class Completion:
    text: str
    seconds: float
    first_token_seconds: float
    tokens: int | None

    @property
    def tokens_per_second(self):
        return round(self.tokens / self.seconds, 2) if self.tokens and self.seconds else None


class Inference:
    def __init__(self, timeout, transport=None):
        self.timeout = timeout
        self.transport = transport

    async def _parts(self, p, path, body):
        headers = {"Accept-Encoding": "identity"}
        if p.token_env:
            token = os.getenv(p.token_env)
            if not token:
                raise Unavailable("Missing local backend credential.")
            headers["Authorization"] = "Bearer " + token
        try:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{p.port}",
                    trust_env=False, follow_redirects=False, timeout=self.timeout,
                    transport=self.transport) as client:
                async with client.stream("POST", path, json=body, headers=headers) as response:
                    response.raise_for_status()
                    if response.headers.get("content-encoding", "identity") != "identity":
                        raise Unavailable("Unexpected response encoding.")
                    size = 0
                    async for part in response.aiter_bytes():
                        size += len(part)
                        if size > 1024 * 1024:
                            raise Unavailable("Local inference response too large.")
                        yield part
        except (httpx.HTTPError, UnicodeError):
            raise Unavailable("Local backend unavailable. Check server, profile and installed model.") from None

    async def chat(self, p, system, prompt, tokens, *, schema=None):
        if len((system + prompt).encode()) + tokens + 128 > p.context:
            raise Unavailable("Prompt exceeds conservative context budget. Shorten it or select a larger context.")
        ollama = p.backend == "ollama"
        body = dict(model=p.model, stream=True, messages=[
            dict(role="system", content=system), dict(role="user", content=prompt)])
        if ollama:
            options = dict(num_ctx=p.context, num_thread=p.threads, num_predict=tokens, temperature=0, seed=42)
            if p.device == "cpu":
                options["num_gpu"] = 0
            body.update(options=options, keep_alive=f"{p.keep_seconds}s")
        else:
            body.update(temperature=0, max_tokens=tokens, stream_options={"include_usage": True})
        if schema is not None:
            if ollama:
                body["format"] = schema
            else:
                body["response_format"] = {"type": "json_schema", "json_schema": {
                    "name": "research_output", "strict": True, "schema": schema}}
        path = "/api/chat" if ollama else "/v1/chat/completions"
        start = time.perf_counter()
        first, count, finished = None, None, False
        buffer, output = b"", ""
        try:
            async with asyncio.timeout(self.timeout):
                async for chunk in self._parts(p, path, body):
                    buffer += chunk
                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        if not line.strip() or line.startswith(b":"):
                            continue
                        data = line.removeprefix(b"data:").strip()
                        if data == b"[DONE]" and not ollama:
                            finished = True
                            continue
                        item = json.loads(data)
                        if "error" in item or finished or item.get("done_reason") == "length":
                            raise ValueError
                        if ollama:
                            content = item.get("message", {}).get("content", "")
                            finished = item.get("done") is True
                            count = item.get("eval_count", count)
                        else:
                            choices = item["choices"]
                            if choices and choices[0].get("finish_reason") in ("length", "content_filter"):
                                raise ValueError
                            content = choices[0]["delta"].get("content") if choices else ""
                            count = (item.get("usage") or {}).get("completion_tokens", count)
                        if content:
                            first = first or time.perf_counter()
                            output += content
                            if len(output) > 16384:
                                raise ValueError
            if not finished or not output.strip() or buffer.strip() or (count is not None and type(count) is not int):
                raise ValueError
        except (TimeoutError, AttributeError, KeyError, TypeError, ValueError, IndexError):
            raise Unavailable("Incomplete or invalid model stream.") from None
        return Completion(output.strip(), time.perf_counter() - start, first - start, count)

    async def embed(self, p, text):
        if "embedding" not in p.roles or len(text.encode()) + 128 > p.context:
            raise Unavailable("Embedding profile or context unavailable.")
        body = dict(model=p.model, input=text)
        ollama = p.backend == "ollama"
        if ollama:
            body.update(truncate=False, keep_alive=f"{p.keep_seconds}s",
                        options=dict(num_ctx=p.context, num_thread=p.threads,
                                     **({"num_gpu": 0} if p.device == "cpu" else {})))
        try:
            async with asyncio.timeout(self.timeout):
                chunks = self._parts(p, "/api/embed" if ollama else "/v1/embeddings", body)
                result = json.loads(b"".join([chunk async for chunk in chunks]))
                vec = result["embeddings"][0] if ollama else result["data"][0]["embedding"]
                if not isinstance(vec, list) or not 1 <= len(vec) <= 8192 or not all(map(math.isfinite, vec)):
                    raise ValueError
                return vec
        except (TimeoutError, KeyError, ValueError, TypeError, IndexError, OverflowError):
            raise Unavailable("Invalid embedding response.") from None
