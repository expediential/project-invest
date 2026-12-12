"""Watch-only native balances. No signing or paper-account access."""

import asyncio
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, Field, model_validator

from project_invest.domain.models import utc_now


class WatchAddress(BaseModel):
    network: Literal["BTC", "ETH"]
    address: str = Field(min_length=14, max_length=90)
    label: str = Field(default="", max_length=40)

    @model_validator(mode="after")
    def public_format(self):
        if self.network == "ETH" and re.fullmatch(r"0x[0-9a-fA-F]{40}", self.address):
            self.address = self.address.lower()
            return self
        if self.network == "BTC":
            if re.fullmatch(r"[13][1-9A-HJ-NP-Za-km-z]{25,34}", self.address):
                return self
            if (self.address.islower() or self.address.isupper()) and re.fullmatch(
                r"bc1[ac-hj-np-z02-9]{11,87}", self.address.lower()
            ):
                self.address = self.address.lower()
                return self
        raise ValueError(
            "Enter a public Bitcoin mainnet or Ethereum address for the selected network"
        )


def _units(value: int, decimals: int) -> str:
    whole, fraction = divmod(abs(value), 10**decimals)
    return ("-" if value < 0 else "") + f"{whole}.{fraction:0{decimals}d}".rstrip(
        "0"
    ).rstrip(".")


class WalletWatch:
    def __init__(self, root: Path, client: httpx.AsyncClient):
        self.path = root / "wallet-watch.sqlite"
        self.client = client
        self.cache = {}
        self.lock = asyncio.Lock()
        self.slots = asyncio.Semaphore(4)

    def _open(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        db.execute(
            "CREATE TABLE IF NOT EXISTS watch(network TEXT, address TEXT, label TEXT, PRIMARY KEY(network,address))"
        )
        return db

    def edit(self, item: WatchAddress, remove=False):
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            key = (item.network, item.address)
            if remove:
                db.execute("DELETE FROM watch WHERE network=? AND address=?", key)
            else:
                if (
                    db.execute("SELECT COUNT(*) FROM watch").fetchone()[0] >= 8
                    and not db.execute(
                        "SELECT 1 FROM watch WHERE network=? AND address=?", key
                    ).fetchone()
                ):
                    raise ValueError("The watchlist already contains eight addresses")
                db.execute(
                    "INSERT INTO watch VALUES (?,?,?) ON CONFLICT(network,address) DO UPDATE SET label=excluded.label",
                    (*key, item.label),
                )

    async def snapshot(self):
        async with self.lock:
            with closing(self._open()) as db:
                rows = db.execute(
                    "SELECT network,address,label FROM watch ORDER BY rowid"
                ).fetchall()
            keys = {(network, address) for network, address, _ in rows}
            self.cache = {k: v for k, v in self.cache.items() if k in keys}
            return {"wallets": await asyncio.gather(*(self._row(*r) for r in rows))}

    async def _row(self, network, address, label):
        key = (network, address)
        previous, due = self.cache.get(key, ({}, 0))
        if time.monotonic() >= due:
            async with self.slots:
                try:
                    data = await self._balance(network, address, previous.get("source"))
                    previous = {
                        **data,
                        "state": "ready",
                        "checked_at": utc_now().isoformat(),
                    }
                except RuntimeError:
                    previous = {
                        **previous,
                        "state": "stale" if "balance" in previous else "unavailable",
                    }
                self.cache[key] = (
                    previous,
                    time.monotonic() + (60 if previous["state"] == "ready" else 15),
                )
        return {"network": network, "address": address, "label": label, **previous}

    async def _balance(self, network, address, preferred=None):
        sources = (
            [
                "https://blockstream.info/api",
                "https://mempool.space/api",
                "https://api.blockcypher.com",
            ]
            if network == "BTC"
            else ["https://ethereum-rpc.publicnode.com", "https://eth.drpc.org"]
        )
        if preferred in sources:
            sources.remove(preferred)
            sources.insert(0, preferred)
        fetch = self._bitcoin if network == "BTC" else self._ethereum
        for url in sources:
            try:
                data = await asyncio.wait_for(fetch(url, address), timeout=3)
                return {**data, "source": url}
            except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError):
                continue
        raise RuntimeError("Balance services unavailable")

    async def _bitcoin(self, url, address):
        blockcypher = url == "https://api.blockcypher.com"
        path = (
            f"/v1/btc/main/addrs/{address}/balance"
            if blockcypher
            else f"/address/{address}"
        )
        response = await self.client.get(url + path)
        response.raise_for_status()
        data = response.json()
        if data["address"] != address:
            raise ValueError("Address mismatch")
        if blockcypher:
            balance, pending = data["balance"], data["unconfirmed_balance"]
            if type(balance) is not int or type(pending) is not int:
                raise ValueError("Invalid satoshi amounts")
        else:
            balance, pending = (
                _net_satoshis(data[key]) for key in ("chain_stats", "mempool_stats")
            )
        if balance < 0:
            raise ValueError("Negative confirmed balance")
        return {"balance": _units(balance, 8), "pending_change": _units(pending, 8)}

    async def _ethereum(self, url, address):
        response = await self.client.post(
            url,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "eth_getBalance",
                "params": [address, "finalized"],
            },
        )
        response.raise_for_status()
        data = response.json()
        if (
            not isinstance(data, dict)
            or type(data.get("id")) is not int
            or data["id"] != 1
            or "error" in data
            or data.get("jsonrpc") != "2.0"
            or not isinstance(data.get("result"), str)
            or not re.fullmatch(r"0x(?:0|[1-9a-fA-F][0-9a-fA-F]{0,63})", data["result"])
        ):
            raise ValueError("Invalid finalized balance")
        return {"balance": _units(int(data["result"], 16), 18)}


def _net_satoshis(stats):
    values = [stats[k] for k in ("funded_txo_sum", "spent_txo_sum")]
    if any(type(v) is not int or v < 0 for v in values):
        raise ValueError("Invalid satoshi amounts")
    return values[0] - values[1]
