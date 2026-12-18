"""Persist complete historical Binance 15-minute blocks, never the live edge."""
from datetime import timedelta
from hashlib import sha256
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import TypeAdapter

from project_invest.domain.instruments import HistoricalBar
from project_invest.providers.base import MarketDataIntegrityError

YEAR_BARS = 365 * 96
STEP = timedelta(minutes=15)
BLOCK = 960  # Ten UTC days fit in one Binance response.
BARS = TypeAdapter(list[HistoricalBar])


def _complete(rows, start, end):
    return (len(rows) == (end - start) // STEP and
            all(row.open_time == start + i * STEP and row.available_at == row.open_time + STEP
                for i, row in enumerate(rows)))


def _digest(path, data):
    return sha256(path.name.encode("ascii") + b"\n" + data).hexdigest().encode("ascii")


def _read(path, start, end):
    try:
        checksum, _, payload = path.read_bytes().partition(b"\n")
        if checksum == _digest(path, payload):
            rows = BARS.validate_json(payload)
            if _complete(rows, start, end):
                return rows
    except (FileNotFoundError, ValueError):
        pass
    return None


def _save(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = BARS.dump_json(rows)
    pending = NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(pending.name)
    try:
        with pending:
            pending.write(_digest(path, payload) + b"\n" + payload)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


async def research_history(provider, root, instrument, start, end):
    """Fetch missing blocks and an uncached tail, requiring every requested bar."""
    pair = instrument.native_symbol
    if not pair.isascii() or not pair.isalnum():
        raise MarketDataIntegrityError("Unexpected Binance symbol")
    width = STEP * BLOCK
    cursor = start - timedelta(seconds=int(start.timestamp()) % int(width.total_seconds()))
    result = []
    # Always re-request at least one completed bar, even exactly at a boundary.
    while cursor + width < end:
        stop = cursor + width
        path = Path(root) / f"{pair}-15m-{int(cursor.timestamp())}.bars"
        rows = _read(path, cursor, stop)
        if rows is None:
            rows = await provider.history(instrument, "15m", cursor, stop)
            if not _complete(rows, cursor, stop):
                raise MarketDataIntegrityError(f"{pair}: incomplete 15m history at {cursor.isoformat()}")
            _save(path, rows)
            await provider.sleep(.15)
        result.extend(rows[max(0, (start - cursor) // STEP):])
        cursor = stop
    tail = await provider.history(instrument, "15m", max(start, cursor), end)
    result.extend(tail)
    if not _complete(result, start, end):
        raise MarketDataIntegrityError(f"{pair}: incomplete 15m research window")
    return result
