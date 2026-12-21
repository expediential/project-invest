import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
import os
from types import SimpleNamespace as Obj

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from project_invest.api import intelligence
from project_invest.rie.launch import child_environment


def configure_local(root):
    config = root / "runtime" / "rie-local.toml"
    config.parent.mkdir()
    config.write_text("approved = true\nquota_mib = 16\n")
    return config


def test_private_automatic_key_is_stable_and_isolated(tmp_path):
    config = configure_local(tmp_path)
    env = {"RIE_BACKEND_LOCAL": "private", "INVEST_RIE_AUTOMATIC": "1", "MISSING": "ok"}
    local = child_environment(env, "api", tmp_path, local=True, crypto=True)
    key = config.with_name("rie-key.txt")
    assert len(local["RIE_TOKEN"]) >= 32 and local["RIE_TOKEN"] == key.read_text()
    assert child_environment(env, "api", tmp_path, local=True, crypto=True) == local
    assert local["RIE_CONFIG"] == str(config) and local["INVEST_RIE_AUTOMATIC"] == "1"
    assert "RIE_TOKEN" not in env
    for role in ("phone_viewer", "research_worker", "trading_worker"):
        assert child_environment(local, role, tmp_path, local=True, crypto=True) == {"MISSING": "ok"}
    assert child_environment(local, "api", tmp_path, local=False, crypto=True) == {"MISSING": "ok"}
    assert child_environment(env, "api", tmp_path, local=True, crypto=False) == {"MISSING": "ok"}
    assert child_environment(dict(env, INVEST_RIE_DISABLED="1"), "api", tmp_path,
                             local=True, crypto=True) == {"MISSING": "ok"}
    if os.name != "nt":
        assert key.stat().st_mode & 0o077 == 0
        key.chmod(0o644)
        assert "RIE_CONFIG" not in child_environment(env, "api", tmp_path, local=True, crypto=True)
        key.chmod(0o600)
    key.write_text("bad")
    assert "RIE_TOKEN" not in child_environment(env, "api", tmp_path, local=True, crypto=True)
    assert key.read_text() == "bad"


def test_interactive_config_and_absent_config_do_not_start_automatic_reviews(tmp_path):
    assert not child_environment({}, "api", tmp_path, local=True, crypto=True)
    config = configure_local(tmp_path)
    manual = dict(RIE_CONFIG=str(config), RIE_TOKEN="z"*40)
    assert child_environment(manual, "api", tmp_path, local=True, crypto=True) == manual
    assert not config.with_name("rie-key.txt").exists()


@pytest.mark.parametrize("invalid", ["invalid = unknown", 'scope = "scheduler"\napproved=true',
                                     "approved=false", "approved=true\nquota_mib=1"])
def test_invalid_or_unapproved_workstation_config_isolated(tmp_path, monkeypatch, invalid, caplog):
    app = FastAPI()
    config = configure_local(tmp_path)
    config.write_text(invalid)
    monkeypatch.setenv("INVEST_RIE_AUTOMATIC", "1")
    monkeypatch.setenv("RIE_TOKEN", "s"*40)
    assert not intelligence.configure(app, config)
    assert not hasattr(app.state, "start_rie") and "s"*40 not in caplog.text


def test_loopback_reviews_share_engine_and_stop_with_api(tmp_path, monkeypatch):
    config = configure_local(tmp_path)
    env = child_environment({}, "api", tmp_path, local=True, crypto=True)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    state = []

    async def watch(self):
        try:
            state.append(self.engine)
            await asyncio.Event().wait()
        finally:
            state.append("stopped")

    @asynccontextmanager
    async def lifespan(app):
        async with AsyncExitStack() as stack:
            app.state.start_rie(stack)
            yield

    monkeypatch.setattr(intelligence.AutomaticResearch, "run", watch)
    app = FastAPI(lifespan=lifespan)
    app.state.container = Obj(storage=Obj(), settings=Obj(
        market_data_provider="binance", execution_mode="paper", remote_auth_required=False,
        allow_mock_data=False, data_root=tmp_path, research_symbols=["BTC/USDT", "ETH/USDT", "SOL/USDT"],
        worker_stale_seconds=120, research_loop_seconds=21600, research_cycle_timeout_seconds=7200))
    assert intelligence.configure(app, config)
    with TestClient(app) as c:
        assert c.get("/api/rie").status_code == 401
        assert c.get("/api/rie/reviews").status_code == 401
        c.headers["Authorization"] = "Bearer "+env["RIE_TOKEN"]
        assert c.get("/api/rie", headers={"X-Invest-Viewer": "crypto-v1"}).status_code == 403
        info = c.get("/api/rie")
        assert info.status_code == 200 and info.json()["automatic"]["state"]
        assert c.get("/api/rie/reviews").json() == info.json()["automatic"]
        assert c.get("/api/rie/reviews", headers={"X-Invest-Viewer": "crypto-v1"}).status_code == 403
        assert 'id="reviewState"' in c.get("/intelligence").text
        assert env["RIE_TOKEN"] not in info.text
        assert state == [app.state.rie_engine] and sorted(state[0].outcome_symbols) == info.json()["symbols"]
    assert state[-1] == "stopped"
