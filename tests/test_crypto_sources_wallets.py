import asyncio
from datetime import timedelta
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from project_invest.domain.models import utc_now
from project_invest.providers.base import MarketDataProviderError
from project_invest.providers.binance import BinanceSpotProvider
from project_invest.providers.spot_quotes import PublicSpotQuotes
from project_invest.services.market_quotes import MarketQuote, MarketQuoteFeed
from project_invest.services.wallet_watch import WatchAddress, WalletWatch


PAIR = "BTC/USDT"
BTC = "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"
ETH = "0x" + "ab" * 20


def test_binance_stream_bootstraps_after_primary_poll_is_cancelled(monkeypatch):
    provider = BinanceSpotProvider()

    async def instrument(symbol):
        return SimpleNamespace(
            native_symbol="BTCUSDT", quote_currency="USDT", status="TRADING"
        )

    class Stream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def recv(self):
            return json.dumps(
                {
                    "stream": "btcusdt@aggTrade",
                    "data": {
                        "e": "aggTrade",
                        "s": "BTCUSDT",
                        "p": "100",
                        "a": 12,
                        "T": int(utc_now().timestamp() * 1000),
                    },
                }
            )

    monkeypatch.setattr(provider, "instrument", instrument)
    monkeypatch.setattr(
        "project_invest.providers.binance.connect", lambda *args, **kw: Stream()
    )

    async def run():
        stream = provider.stream_quotes([PAIR])
        try:
            observed = await anext(stream)
            assert observed.symbol == PAIR and observed.transport == "stream"
        finally:
            await stream.aclose()

    asyncio.run(run())


def test_wallet_host_routes_require_write_access_and_use_persistent_watchlist(
    tmp_path, monkeypatch
):
    from project_invest.api import app as api_module
    from project_invest.config import Settings
    from project_invest.container import build_container

    container = build_container(
        Settings(
            environment="test",
            data_root=tmp_path,
            market_data_provider="mock",
            allow_mock_data=True,
            use_market_universes=False,
            research_symbols=["ABC"],
            api_auth_token="wallet-route-test",
            job_executor_enabled=False,
            runtime_monitor_enabled=False,
        )
    )
    monkeypatch.setattr(api_module, "build_container", lambda _: container)
    with TestClient(api_module.app) as client:
        item = {"address": BTC, "network": "BTC", "label": "example"}
        assert client.post("/api/wallets", json=item).status_code == 401
        client.headers["Authorization"] = "Bearer wallet-route-test"
        assert client.post("/api/wallets", json=item).status_code == 200

        async def unavailable(*args):
            raise RuntimeError("fixture outage")

        monkeypatch.setattr(api_module.app.state.wallet_watch, "_balance", unavailable)
        row = client.get("/api/wallets").json()["wallets"][0]
        assert (
            row["address"] == BTC
            and row["state"] == "unavailable"
            and "balance" not in row
        )
        assert client.post("/api/wallets/remove", json=item).status_code == 200
        assert client.get("/api/wallets").json() == {"wallets": []}


def quote(source="primary", seconds=0):
    return MarketQuote(
        symbol=PAIR,
        currency="USDT",
        source=source,
        price=100,
        note="test trade",
        observed_at=utc_now() - timedelta(seconds=seconds),
    )


def test_quote_failure_explains_future_market_timestamps():
    async def run():
        async def primary(symbol):
            return quote(seconds=-2500)
        transport = httpx.MockTransport(lambda _: httpx.Response(503))
        async with httpx.AsyncClient(transport=transport) as client:
            provider = PublicSpotQuotes(SimpleNamespace(fetch_quote=primary), client, hedge_seconds=0)
            with pytest.raises(MarketDataProviderError, match="ahead of this host"):
                await provider.fetch_quote(PAIR)
    asyncio.run(run())


@pytest.mark.parametrize(
    "winner", ["primary", "OKX spot", "Coinbase Exchange", "Gate spot", "delayed"]
)
def test_quotes_hedge_and_select_exact_observations(winner):
    async def run():
        seen = []
        stopped = asyncio.Event()

        async def primary(symbol):
            if winner == "OKX spot":
                try:
                    await asyncio.Event().wait()
                finally:
                    stopped.set()
            return quote(seconds=0 if winner == "primary" else 301)

        async def exchange(request):
            seen.append(request.url.host)
            if request.url.host == "api.gateio.ws":
                assert request.url.params["currency_pair"] == "BTC_USDT"
                if winner != "Gate spot":
                    return httpx.Response(503)
                return httpx.Response(
                    200,
                    json=[
                        {
                            "currency_pair": "BTC_USDT",
                            "price": "100",
                            "create_time_ms": str(utc_now().timestamp() * 1000),
                        }
                    ],
                )
            if request.url.host == "www.okx.com":
                assert request.url.params["instId"] == "BTC-USDT"
                return httpx.Response(
                    200,
                    json={
                        "code": "0",
                        "data": [
                            {
                                "instId": "BTC-USDT"
                                if winner == "OKX spot"
                                else "BTC-USD",
                                "px": "101",
                                "ts": str(int(utc_now().timestamp() * 1000)),
                            }
                        ],
                    },
                )
            assert request.url.path == "/products/BTC-USDT/ticker"
            if winner in {"OKX spot", "Gate spot"}:
                return httpx.Response(503)
            age = 200 if winner == "delayed" else 0
            return httpx.Response(
                200,
                json={
                    "price": "99",
                    "time": (utc_now() - timedelta(seconds=age)).isoformat(),
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(exchange)) as client:
            provider = PublicSpotQuotes(
                SimpleNamespace(fetch_quote=primary), client, hedge_seconds=0.03
            )
            result = await provider.fetch_quote(PAIR)
            assert result.source == (
                "Coinbase Exchange" if winner == "delayed" else winner
            )
            assert (not seen) == (winner == "primary")
            if winner == "OKX spot":
                assert stopped.is_set()
            if winner == "delayed":
                assert (utc_now() - result.observed_at).total_seconds() >= 200

    asyncio.run(run())


@pytest.mark.parametrize(
    "status, expected", [(503, "api.binance.com"), (429, "data-api.binance.vision")]
)
def test_binance_retries_same_venue(status, expected):
    async def run():
        hosts = []

        def exchange(request):
            hosts.append(request.url.host)
            return httpx.Response(status if len(hosts) == 1 else 200, json=[])

        provider = BinanceSpotProvider(sleep=lambda _: asyncio.sleep(0))
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(exchange), base_url=provider.base_url
        ) as client:
            assert await provider._get(client, "/api/v3/aggTrades", {}) == []
        assert hosts == ["data-api.binance.vision", expected]

    asyncio.run(run())


def test_clock_retry_returns_to_primary_and_times_only_success(monkeypatch):
    from project_invest.providers import binance

    now = utc_now()
    ticks = [10.0]
    hosts = []
    monkeypatch.setattr(binance, "monotonic", lambda: ticks[0])
    monkeypatch.setattr(binance, "utc_now", lambda: now)

    async def sleep(delay):
        ticks[0] += delay

    def exchange(request):
        hosts.append(request.url.host)
        if len(hosts) == 1:
            ticks[0] += 5
            raise httpx.ReadTimeout("first request timed out")
        if len(hosts) == 2:
            raise httpx.ConnectError("secondary unreachable")
        ticks[0] += .2
        return httpx.Response(200, json={"serverTime": int(now.timestamp() * 1000) - 100})

    provider = BinanceSpotProvider(transport=httpx.MockTransport(exchange), sleep=sleep)
    assert abs(asyncio.run(provider.verified_market_time()) - now.timestamp()) < .002
    assert hosts == ["data-api.binance.vision", "api.binance.com", "data-api.binance.vision"]


def test_chart_starts_new_series_on_exchange_switch():
    feed = MarketQuoteFeed(None, [PAIR])
    first = quote("venue A", 2).model_copy(update={"aggregate_trade_id": 100})
    second = quote("venue B").model_copy(update={"aggregate_trade_id": 2, "price": 90})
    feed._record(PAIR, first)
    feed._record(PAIR, second)
    assert list(feed.history[PAIR]) == [
        (int(second.observed_at.timestamp() * 1000), 90)
    ]


def test_wallet_failover_precision_persistence_and_stale_balance(tmp_path):
    async def run():
        seen = []
        outage = False

        def backend(request):
            seen.append(request.url.host)
            if outage or request.url.host == "blockstream.info":
                return httpx.Response(503)
            if request.url.host == "mempool.space":
                return httpx.Response(
                    200,
                    json={
                        "address": BTC,
                        "chain_stats": {
                            "funded_txo_sum": 100000005,
                            "spent_txo_sum": 2,
                        },
                        "mempool_stats": {"funded_txo_sum": 0, "spent_txo_sum": 1},
                    },
                )
            if request.url.host == "ethereum-rpc.publicnode.com":
                return httpx.Response(200, json=[])
            body = json.loads(request.content)
            assert body["method"] == "eth_getBalance" and body["params"] == [
                ETH,
                "finalized",
            ]
            return httpx.Response(
                200, json={"jsonrpc": "2.0", "id": 1, "result": hex(2**70 + 1)}
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(backend)) as client:
            writer = WalletWatch(tmp_path, client)
            btc = WatchAddress(network="BTC", address=BTC, label="original")
            writer.edit(btc)
            writer.edit(btc.model_copy(update={"label": "renamed"}))
            writer.edit(WatchAddress(network="ETH", address=ETH))
            watch = WalletWatch(tmp_path, client)
            rows = (await watch.snapshot())["wallets"]
            assert rows[0]["label"] == "renamed" and rows[0]["balance"] == "1.00000003"
            assert rows[0]["pending_change"] == "-0.00000001"
            assert rows[1]["balance"] == "1180.591620717411303425"
            assert (await watch.snapshot())["wallets"] == rows and len(seen) == 4
            outage = True
            watch.cache[(btc.network, BTC)] = rows[0], 0
            stale = (await watch.snapshot())["wallets"][0]
            assert (
                stale["state"] == "stale"
                and stale["checked_at"] == rows[0]["checked_at"]
            )
            assert stale["balance"] == rows[0]["balance"]
            watch.edit(btc, remove=True)
            assert len((await watch.snapshot())["wallets"]) == 1
            with pytest.raises(ValueError):
                WatchAddress(network="ETH", address="a" * 64)

    asyncio.run(run())


def test_bitcoin_recovers_using_blockcypher_and_reuses_last_good_provider(tmp_path):
    async def run():
        seen = []

        def backend(request):
            seen.append(request.url.host)
            if request.url.host != "api.blockcypher.com":
                return httpx.Response(503)
            return httpx.Response(
                200, json={"address": BTC, "balance": 12, "unconfirmed_balance": -2}
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(backend)) as client:
            watch = WalletWatch(tmp_path, client)
            data = await watch._balance("BTC", BTC)
            assert (
                data["balance"] == "0.00000012"
                and data["pending_change"] == "-0.00000002"
            )
            assert len(seen) == 3
            assert await watch._balance("BTC", BTC, data["source"]) == data
            assert seen[3:] == ["api.blockcypher.com"]

    asyncio.run(run())


def test_wallet_denies_ambiguous_finalized_balance_replies(tmp_path):
    async def run():
        for overrides in ({"id": True}, {"error": {"code": -1}}, {"result": "0x00"}, {"result": None}):
            payload = {"jsonrpc": "2.0", "id": 1, "result": "0x1", **overrides}
            transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
            async with httpx.AsyncClient(transport=transport) as client:
                with pytest.raises(ValueError, match="Invalid finalized"):
                    await WalletWatch(tmp_path, client)._ethereum("https://rpc.test", "0x" + "1" * 40)
    asyncio.run(run())
