import json
from pathlib import Path

import pytest

from project_invest.storage.data_lake import LocalDataLake


@pytest.mark.parametrize("code,failures,attempts", [(5, 1, 2), (32, 2, 3), (33, 8, 6), (112, 1, 1)])
def test_snapshot_retries_only_transient_rename_errors(tmp_path, monkeypatch, code, failures, attempts):
    lake = LocalDataLake(tmp_path)
    path = tmp_path / "state" / "runtime-status.json"
    lake._write_json(path, {"generation": 1})
    original = Path.replace
    calls = []

    def replace(source, target):
        calls.append(source)
        assert json.loads(path.read_bytes()) == {"generation": 1}
        if len(calls) <= failures:
            err = OSError("simulated Windows error")
            err.winerror = code
            raise err
        return original(source, target)

    monkeypatch.setattr(Path, "replace", replace)
    if failures >= attempts:
        with pytest.raises(OSError, match="simulated Windows error"):
            lake._write_json(path, {"generation": 2})
        assert json.loads(path.read_bytes()) == {"generation": 1}
    else:
        lake._write_json(path, {"generation": 2})
        assert json.loads(path.read_bytes()) == {"generation": 2}
    assert len(calls) == attempts and len(set(calls)) == 1
    assert not calls[0].exists()
