import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as Obj
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from project_invest.api.home import render_home
from project_invest.api.intelligence import install
from project_invest.domain.models import Candle
from project_invest.rie import engine
from project_invest.rie.evidence import snapshot
from project_invest.rie.inference import Allocation, Completion, Unavailable
from project_invest.rie.memory import Notebook


def policy():
    return Allocation.read(Path(__file__).parents[1] / "deploy/rie.example.toml")


class Storage:
    def __init__(self):
        t = datetime(2026, 1, 2, tzinfo=timezone.utc)
        self.report = Obj(report_id=uuid4(), finished_at=t, provider="binance_public_spot", interval="15m",
            symbol_data_errors={}, results=[Obj(symbol="SOL", evolution=Obj(promotion_finalists=[]))],
            catalog_observations={"SOL": {"abc": Obj(last_input_candle=t)}})
        self.rows = [Candle(symbol="SOL", timestamp=t+timedelta(minutes=15*i),
                      open=10, high=22, low=9, close=10 if i <= 0 else 22,
                      data_source="binance_public_spot") for i in range(-32, 2)]

    def load_latest_report(self, stream):
        assert stream == "research"
        return self.report

    def load_candles(self, symbol, interval, stage):
        assert (symbol, interval, stage) == ("SOL", "15m", "processed")
        return self.rows


def test_projection_excludes_future_and_rejects_discontinuous_data():
    storage = Storage()
    assert snapshot(storage, "SOL")["market"]["close"] == 10
    storage.rows.pop(5)
    with pytest.raises(Unavailable):
        snapshot(storage, "SOL")
    storage.report.provider = "mock"
    with pytest.raises(Unavailable):
        snapshot(storage, "SOL")


def test_private_gateway_and_memory(tmp_path):
    app = FastAPI()
    app.state.container = Obj(storage=Storage(), settings=Obj(data_root=tmp_path, research_symbols=["SOL"]))
    key = "X"*40
    install(app, policy(), key)
    assert "/intelligence" in render_home("App", intelligence=True)
    assert "/intelligence" not in render_home("App", viewer=True, intelligence=True)
    with TestClient(app) as c:
        assert key not in c.get("/intelligence").text
        assert c.post("/api/rie/ask", content="not json").status_code == 401
        c.headers["Authorization"] = "Bearer " + key
        assert c.get("/api/rie", headers={"X-Invest-Viewer":"crypto-v1"}).status_code == 403
        assert c.get("/api/rie", headers={"host":"unknown.example"}).status_code == 403
        assert c.post("/api/rie/ask", content=b"a"*32769).status_code == 413
        data = {"symbol":"SOL", "question":"Summarize"}
        assert c.post("/api/rie/ask", json=data | {"execute":"buy"}).status_code == 422
        assert c.post("/api/rie/ask", json=data | {"profile":"auto"}).status_code == 503
        assert not (tmp_path / "rie").exists()
        res = c.post("/api/rie/ask", json=data | {"save":True})
        assert res.status_code == 200 and res.json()["answer"] is None
        assert res.headers["cache-control"] == "no-store"
        notes = c.get("/api/rie/notes").json()
        assert len(notes) == 1 and notes[0]["source"] == res.json()["sources"]["S1"]
        assert c.delete("/api/rie/notes/1").status_code == 409
        assert c.delete("/api/rie/notes/1", headers={"X-Confirm-Delete":"1"}).json()["deleted"] == 1
        assert not c.get("/api/rie/notes").json()
        note = dict(symbol="SOL", source="personal", kind="preference", body="Report risk first")
        assert c.post("/api/rie/notes", json=note).status_code == 409
        headers = {"X-Confirm-Save":"preference"}
        assert c.post("/api/rie/notes", json=note, headers=headers).status_code == 200
        assert c.post("/api/rie/notes", json=note | {"body": "secret=private"}, headers=headers).status_code == 503
        assert len(c.get("/api/rie/notes").json()) == 1


def test_memory_retention_and_embedding_scope(tmp_path):
    db = Notebook(tmp_path, policy())
    db.save("SOL", "document", "test", "a", "m", [1.,0.])
    db.save("BTC", "document", "test", "b", "m", [1.,0.])
    assert db.recall("SOL", "different", "m", [1.,0.]) == {"note-1":"a"}
    assert not db.recall("SOL", "different", "other", [1.,0.])
    with db.connect() as conn:
        conn.execute("UPDATE notes SET created=0")
    assert not db.export()


def test_budget_independent_checks_and_credential_rejection(tmp_path, monkeypatch):
    p = policy()
    e = engine.Engine(Storage(), tmp_path, p)
    monkeypatch.setattr(engine, "discover", lambda: {})
    monkeypatch.setattr(Allocation, "choose", lambda *args: p.profiles[0])
    called = []

    async def respond(profile, system, prompt, tokens):
        assert "PRIVATE" not in prompt
        called.append(prompt)
        return Completion("Claim 12345678 [S1]", 1, .1, 10)
    monkeypatch.setattr(e.client, "chat", respond)
    monkeypatch.setenv("RIE_BACKEND_TEST", "PRIVATE_password")
    with pytest.raises(Unavailable):
        asyncio.run(e.ask(engine.Query(symbol="SOL", document="PRIVATE_password", profile="local")))
    result = asyncio.run(e.ask(engine.Query(symbol="SOL", profile="local", budget="research", task="quant")))
    assert len(called) == 4 and "12345678" not in called[1] and "12345678" in called[2]
    assert not result["verified"] and result["warnings"]
    assert "12345678" not in result["answer"]
    assert e.active is None and e.pending == 0
    e.pending = 3
    with pytest.raises(Unavailable, match="queue full"):
        asyncio.run(e.ask(engine.Query(symbol="SOL")))


def test_currency_amount_cannot_be_reported_as_a_percentage():
    facts = {"currency":"USDT", "finalists":[{"return_pct":-.6353, "net":-63.5256}]}
    assert engine.assess("BTC produced a holdout return of -63.5256%. [S1]", facts)
    assert engine.assess("Return −63.5256 percent. [S1]", facts)
    assert engine.assess("Loss -0.6353 USDT [S1]", facts)
    assert not engine.assess("Return -0.6353%, net -63.5256 USDT [S1]", facts)


def test_quote_lookup_excludes_old_notes_and_market_data(tmp_path, monkeypatch):
    p = policy()
    e = engine.Engine(Storage(), tmp_path, p)
    monkeypatch.setattr(engine, "discover", lambda: {})
    monkeypatch.setattr(Allocation, "choose", lambda *args: p.profiles[0])
    e.book.save("SOL", "preference", "review", "never send this to the excerpt tool")
    replies = ['{"status":"unknown","value":"","quote":""}',
               '{"status":"found","value":"31 USD","quote":"Sales totaled 31 USD."}',
               '{"status":"found","value":"99 USD","quote":"Sales totaled 99 USD."}']
    async def answer(profile, system, prompt, tokens, *, schema):
        assert "never send" not in prompt and "S1" not in prompt and "market" not in prompt
        assert set(schema["required"]) == {"value", "quote", "status"}
        return Completion(replies.pop(0), 1, .5, 12)
    monkeypatch.setattr(e.client, "chat", answer)
    request = engine.Query(symbol="SOL", profile="local", task="extract", recall=True,
                           question="How much were sales?", document="Sales grew.")
    missing = asyncio.run(e.ask(request))
    assert missing["answer"].startswith("Unknown")
    request.document = "Sales totaled 31 USD."
    assert "31 USD [D1]" in asyncio.run(e.ask(request))["answer"]
    with pytest.raises(Unavailable, match="valid source quotation"):
        asyncio.run(e.ask(request))
