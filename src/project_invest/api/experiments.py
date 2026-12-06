from datetime import date

from fastapi import HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, model_validator

from project_invest.api.research_ui import research_page
from project_invest.domain.models import ResearchJob
from project_invest.services.experiments import ExperimentSpec
from project_invest.services.market_time import CALENDAR_SOURCES, CALENDAR_VERSION, sessions


class EquitySnapshotRequest(BaseModel):
    symbol: str = Field(pattern=r"^[A-Z0-9&.-]{1,30}\.NS$")
    start: date
    end: date

    @model_validator(mode="after")
    def range(self):
        if self.start >= self.end or (self.end-self.start).days > 366:
            raise ValueError("Snapshot must cover 1–366 days")
        list(sessions(self.start, self.end))
        return self


def install_experiment_routes(app, authorize, page_response=None):
    def engine(request):
        return request.app.state.experiments

    def access(request):
        authorize(request)
        if request.app.state.job_executor is None:
            raise HTTPException(503, "LOCAL-LITE is disabled")

    @app.get("/research", response_class=HTMLResponse)
    def page(request: Request):
        return page_response(request, PAGE) if page_response else PAGE

    @app.get("/api/research/calendar")
    def calendar():
        return {"version": CALENDAR_VERSION, "covered_years": [2025], "sources": CALENDAR_SOURCES,
                "availability_assumption": "Equity daily close plus 15 minutes; crypto close plus 60 seconds in cross-market features"}

    @app.get("/api/atlas/datasets")
    def datasets(request: Request):
        return request.app.state.market_atlas.datasets()

    @app.post("/api/atlas/equity", status_code=202)
    def equity(payload: EquitySnapshotRequest, request: Request):
        access(request)
        job = ResearchJob(job_type="equity_ingestion", purpose="NSE snapshot " + payload.symbol,
                          experiment_config=payload.model_dump(mode="json"))
        request.app.state.container.storage.create_job(job)
        return job

    @app.post("/api/experiments", status_code=202)
    def submit(payload: ExperimentSpec, request: Request):
        access(request)
        try:
            return engine(request).submit(payload)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/experiments")
    def listing(request: Request, limit: int = Query(50, ge=1, le=100)):
        records = engine(request).list(limit)
        return [{key: value for key, value in record.items() if key != "result"} for record in records]

    @app.get("/api/experiments/compare")
    def compare(request: Request, left: str, right: str):
        try:
            a, b = engine(request).get(left), engine(request).get(right)
        except KeyError as exc:
            raise HTTPException(404, "Attempt not found") from exc
        same_data = a["specification"]["datasets"] == b["specification"]["datasets"]
        same_windows = all(a["specification"][k] == b["specification"][k] for k in ("start", "train_end", "validation_end", "end"))
        return {"left": a, "right": b, "same_data_and_windows": same_data and same_windows,
                "warning": "Compare only compatible data, windows, units and methods; no automatic winner is selected."}

    @app.get("/api/experiments/{attempt_id}")
    def detail(attempt_id: str, request: Request):
        try:
            return engine(request).get(attempt_id)
        except KeyError as exc:
            raise HTTPException(404, "Attempt not found") from exc

    @app.post("/api/experiments/{attempt_id}/reproduce", status_code=202)
    def reproduce(attempt_id: str, request: Request):
        access(request)
        try:
            return engine(request).reproduce(attempt_id)
        except KeyError as exc:
            raise HTTPException(404, "Attempt not found") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


PAGE = research_page("experiments")
