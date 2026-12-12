import asyncio
import os
import subprocess
import sys
from datetime import datetime, timezone
from time import monotonic

import httpx
import pytest

from project_invest.domain import clock
from project_invest.services import market_clock


def test_independent_clocks_must_agree_before_correcting_time():
    def sample(other, headers=None):
        def reply(request):
            if request.url.host == "data-api.binance.vision":
                return httpx.Response(200, json={"serverTime": 1800000000000})
            if request.url.host == "api.kraken.com":
                return httpx.Response(200, json={"error": [], "result": {"unixtime": other}}, headers=headers)
            return httpx.Response(200, json={"epoch": other}, headers=headers)
        return asyncio.run(market_clock.verified_epoch(httpx.MockTransport(reply)))

    assert sample(1800000000) + monotonic() == pytest.approx(1800000000, abs=1, rel=0)
    with pytest.raises(ValueError, match="disagree"):
        sample(1800001000)
    with pytest.raises(ValueError, match="cached"):
        sample(1800000000, {"Age": "20"})
    with pytest.raises(ValueError, match="Unusable"):
        sample(True)


@pytest.mark.parametrize("coinbase", [503, 200])
def test_independent_clock_fails_over_on_outage_or_disagreement(coinbase):
    calls = []
    def reply(request):
        host = request.url.host
        calls.append(host)
        if host == "data-api.binance.vision":
            return httpx.Response(200, json={"serverTime": 1800000000000})
        if host == "api.exchange.coinbase.com":
            return httpx.Response(coinbase, json={"epoch": 1800001680})
        return httpx.Response(200, json={"error": [], "result": {"unixtime": 1800000000}})
    epoch = asyncio.run(market_clock.verified_epoch(httpx.MockTransport(reply)))
    assert epoch + monotonic() == pytest.approx(1800000000, abs=1, rel=0)
    assert calls[-1] == "api.kraken.com"


@pytest.mark.parametrize("offset", [-1681, 1681])
def test_launcher_and_child_share_verified_utc_even_when_host_is_wrong(monkeypatch, offset):
    async def sample():
        return datetime.now(timezone.utc).timestamp() + offset - monotonic()

    monkeypatch.setattr(market_clock, "verified_epoch", sample)
    env = os.environ.copy()
    with market_clock.shared_market_clock(env, True):
        result = subprocess.check_output(
            [sys.executable, "-c", "from project_invest.domain.clock import utc_now; print(utc_now().timestamp())"],
            env=env, text=True,
        )
        assert abs(float(result) - clock.utc_now().timestamp()) < 2
        assert (clock.utc_now() - datetime.now(timezone.utc)).total_seconds() == pytest.approx(offset, abs=1)
    assert abs((clock.utc_now() - datetime.now(timezone.utc)).total_seconds()) < 1


def test_local_clock_picks_up_recovery_after_startup_outage(tmp_path, monkeypatch):
    path = tmp_path / "utc"
    tick = [100.]
    monkeypatch.setattr(clock, "monotonic", lambda: tick[0])
    local = clock.RunClock(path)
    assert abs((local.now() - datetime.now(timezone.utc)).total_seconds()) < 1
    tick[0] += 30
    path.write_text(str(1800000000 - tick[0]), encoding="ascii")
    assert local.now().timestamp() == 1800000000
    tick[0] += 5
    path.write_text("invalid", encoding="ascii")
    assert local.now().timestamp() == 1800000005
