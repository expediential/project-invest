"""Private gateway for a shared local paper data directory. No trading workers."""
import argparse
import os
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
import uvicorn

from project_invest.api.intelligence import install
from project_invest.storage.data_lake import LocalDataLake
from .hardware import discover
from .inference import Allocation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--data", type=Path, default=Path("runtime/crypto_paper"))
    parser.add_argument("--port", type=int, default=8041)
    args = parser.parse_args()
    policy = Allocation.read(args.config)
    hardware = discover(args.data)
    if policy.scope == "scheduler" or hardware["scheduler"]["clients"] or hardware["scheduler"]["job"]:
        if policy.scope != "scheduler" or not hardware["scheduler"]["job"] or not policy.approved:
            parser.error("Require approved scheduler profile inside an allocated compute job.")
    if not (args.data / "reports/latest-research.json").is_file():
        parser.error("Supply an existing paper data directory with a completed research report.")
    lake = LocalDataLake(args.data)
    symbols = lake.load_latest_report().symbols
    app = FastAPI(docs_url=None, openapi_url=None, redoc_url=None)
    app.state.container = SimpleNamespace(storage=lake,
        settings=SimpleNamespace(data_root=args.data, research_symbols=symbols))
    install(app, policy, os.getenv("RIE_TOKEN"))
    uvicorn.run(app, host="127.0.0.1", port=args.port, proxy_headers=False, access_log=False)


if __name__ == "__main__":
    main()
