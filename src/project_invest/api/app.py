from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
import sqlite3
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

from project_invest.domain.clock import utc_now as _utc_now
from project_invest.api.dashboard import render_dashboard
from project_invest.api.home import render_home
from project_invest.api.schemas import ResearchJobRequest, ResearchRunRequest, TargetQuery
from project_invest.config import settings
from project_invest.container import ServiceContainer, build_container
from project_invest.services.universe import (
    default_crypto_universe,
    default_forex_universe,
    default_nasdaq_universe,
    default_nse_universe,
    default_nyse_universe,
    resolve_symbol_groups,
    resolve_symbols,
    symbol_market_map,
)
from project_invest.services.portfolio_summary import PortfolioSummaryService
from project_invest.services.portfolio_chart import PortfolioChart, portfolio_chart
from project_invest.storage.data_lake import PaperLedgerError
from project_invest.services.job_queue import LocalResearchJobExecutor, summarize_jobs
from project_invest.services.runtime_monitor import RuntimeMonitor
from project_invest.services.market_atlas import MarketAtlas
from project_invest.services.market_quotes import MarketQuoteFeed
from project_invest.services.target_frequency import TargetHistory, target_frequency
from project_invest.services.target_memory import TargetMemory
from project_invest.services.automatic_targets import AutomaticTargets
from project_invest.api.release_ui import release_id, release_page
from project_invest.providers.base import MarketDataProviderError
from project_invest.providers.binance import BinanceSpotProvider
from project_invest.providers.spot_quotes import PublicSpotQuotes
from project_invest.services.wallet_watch import WalletWatch, WatchAddress
from project_invest.api.atlas import install_atlas_routes
from project_invest.services.experiments import ExperimentEngine
from project_invest.api.experiments import install_experiment_routes


def _load_runtime_statuses(container: ServiceContainer) -> tuple[dict[str, object], str | None]:
    try:
        statuses = container.storage.load_runtime_statuses()
    except Exception as exc:
        return {}, f"Runtime status storage could not be read: {exc}"
    return {status.component: status for status in statuses}, None


def _job_queue_available(container: ServiceContainer) -> bool:
    return all(
        callable(getattr(container.storage, method, None))
        for method in ("create_job", "list_jobs", "get_job", "update_job", "claim_next_job")
    )


def _job_runtime_view(request: Request, container: ServiceContainer) -> dict[str, object]:
    executor = getattr(request.app.state, "job_executor", None)
    if not _job_queue_available(container):
        return {"state": "unavailable", "supported": False, "records": [], "error": "Storage backend does not support durable jobs."}
    try:
        summary = summarize_jobs(container.storage)
    except Exception as exc:
        return {"state": "degraded", "supported": True, "records": [], "error": str(exc)}
    state = "running" if executor and executor.current_job_id else "idle"
    return {
        "state": state,
        "supported": executor is not None,
        "executor_enabled": executor is not None,
        "current_job_id": executor.current_job_id if executor else None,
        "last_success_at": executor.last_success_at if executor else None,
        "last_error": executor.last_error if executor else None,
        "records": summary["jobs"],
        "counts": summary["counts"],
        "stale_job_ids": summary["stale_job_ids"],
        "note": summary["note"],
        "error": None,
    }


def _runtime_component_view(status, stale_after_seconds: int) -> dict[str, object]:
    if status is None:
        return {
            "state": "not_reported",
            "reported_state": None,
            "heartbeat_at": None,
            "started_at": None,
            "cycle_started_at": None,
            "last_success_at": None,
            "last_error": None,
            "last_error_at": None,
            "last_cycle_duration_seconds": None,
            "message": "No heartbeat has been received from this worker process.",
        }
    now = _utc_now()
    heartbeat_age = max(0.0, (now - status.heartbeat_at).total_seconds())
    # Both working and waiting workers now publish independently every 15 seconds.
    is_stale = status.state.value != "stopped" and heartbeat_age > stale_after_seconds
    return {
        "state": "stale" if is_stale else status.state.value,
        "reported_state": status.state.value,
        "heartbeat_at": status.heartbeat_at,
        "heartbeat_age_seconds": round(heartbeat_age, 1),
        "process_id": status.process_id,
        "next_cycle_at": status.next_cycle_at,
        "cycle_reason": status.cycle_reason,
        "restart_count": status.restart_count,
        "stale_after_seconds": stale_after_seconds,
        "started_at": status.started_at,
        "cycle_started_at": status.cycle_started_at,
        "last_success_at": status.last_success_at,
        "last_error": status.last_error,
        "last_error_at": status.last_error_at,
        "last_cycle_duration_seconds": status.last_cycle_duration_seconds,
        "message": (
            "Worker heartbeat is stale; it may be blocked or the process may have exited."
            if is_stale
            else None
        ),
    }


def _market_data_view(container: ServiceContainer, symbols: list[str]) -> dict[str, object]:
    interval = container.settings.trading_interval
    latest_timestamp = None
    sources: set[str] = set()
    try:
        for symbol in symbols:
            candles = container.storage.load_candles(symbol, interval, stage="processed")
            if candles:
                latest = candles[-1]
                latest_timestamp = max(latest_timestamp, latest.timestamp) if latest_timestamp else latest.timestamp
                sources.add(latest.data_source)
    except Exception as exc:
        return {"state": "degraded", "last_success_at": None, "sources": [], "error": str(exc)}
    if latest_timestamp is None:
        return {"state": "unavailable", "last_success_at": None, "sources": [], "error": None}
    age_seconds = max(0.0, (_utc_now() - latest_timestamp).total_seconds())
    stale_after = _interval_stale_after_seconds(interval)
    return {
        "state": "fresh" if age_seconds <= stale_after else "stale",
        "last_success_at": latest_timestamp,
        "age_seconds": round(age_seconds, 1),
        "stale_after_seconds": stale_after,
        "sources": sorted(sources),
        "error": None,
    }


def _interval_stale_after_seconds(interval: str) -> int:
    normalized = interval.strip().lower()
    units = {"m": 60, "h": 3_600, "d": 86_400, "wk": 604_800}
    for suffix, multiplier in units.items():
        if normalized.endswith(suffix):
            try:
                return max(300, int(normalized[: -len(suffix)]) * multiplier * 3)
            except ValueError:
                break
    return int(timedelta(days=3).total_seconds())


@asynccontextmanager
async def lifespan(app: FastAPI):
    container = build_container(settings)
    async with AsyncExitStack() as cleanup:
        cleanup.callback(container.close)
        app.state.container = container
        app.state.market_atlas = MarketAtlas(container.settings.data_root / "atlas")
        app.state.experiments = ExperimentEngine(container.settings.data_root / "evidence", app.state.market_atlas, container.storage)
        app.state.started_at = _utc_now()
        app.state.runtime_monitor = RuntimeMonitor(
            sample_interval_seconds=container.settings.runtime_monitor_interval_seconds,
            history_size=container.settings.runtime_monitor_history_size,
        )
        cleanup.push_async_callback(app.state.runtime_monitor.stop)
        if container.settings.runtime_monitor_enabled:
            await app.state.runtime_monitor.start()
        app.state.job_executor = None
        if container.settings.job_executor_enabled and _job_queue_available(container):
            executor = LocalResearchJobExecutor(
                storage=container.storage, research_lab=container.research_lab,
                poll_interval_seconds=container.settings.job_executor_poll_seconds,
                market_atlas=app.state.market_atlas, experiments=app.state.experiments,
                job_timeout_seconds=container.settings.local_lite_job_timeout_seconds,
            )
            cleanup.push_async_callback(executor.stop)
            await executor.start()
            app.state.job_executor = executor
        app.state.resolved_symbols = resolve_symbols(
            container.settings.research_symbols, container.settings.use_market_universes,
            container.settings.market_universes,
        )
        app.state.resolved_groups = resolve_symbol_groups(
            app.state.resolved_symbols, container.settings.symbol_groups, container.settings.symbol_group_size,
        )
        public_client = await cleanup.enter_async_context(httpx.AsyncClient(timeout=5))
        app.state.wallet_watch = WalletWatch(container.settings.data_root, public_client)
        provider = getattr(getattr(container, "ingestion", None), "primary_provider", None)
        app.state.target_history = TargetHistory(provider) if isinstance(provider, BinanceSpotProvider) else None
        app.state.minute_history = TargetHistory(provider, minute_bars=True) if app.state.target_history else None
        app.state.target_memory = None
        app.state.automatic_targets = None
        if isinstance(provider, BinanceSpotProvider):
            memory = TargetMemory(container.settings.data_root, provider)
            app.state.target_memory = memory
            cleanup.push_async_callback(memory.stop, asyncio.create_task(memory.run()))
            automatic = AutomaticTargets(app.state.target_history, memory, app.state.resolved_symbols)
            app.state.automatic_targets = automatic
            cleanup.push_async_callback(memory.stop, asyncio.create_task(automatic.run()))
            provider = PublicSpotQuotes(provider, public_client)
        app.state.quote_feed = MarketQuoteFeed(
            provider,
            app.state.resolved_symbols,
            refresh_seconds=container.settings.market_quote_refresh_seconds,
            max_symbols=container.settings.market_quote_max_symbols,
        )
        cleanup.push_async_callback(app.state.quote_feed.stop)
        await app.state.quote_feed.start()
        if start_rie := getattr(app.state, "start_rie", None):
            start_rie(cleanup)
        yield


app = FastAPI(title=settings.app_name, lifespan=lifespan)


@app.exception_handler(PaperLedgerError)
async def paper_ledger_unavailable(request: Request, exc: PaperLedgerError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(exc)})

_LOCAL_AUTH_COOKIE = "project_invest_local_auth"


def get_container(request: Request) -> ServiceContainer:
    return request.app.state.container


def _is_loopback_request(request: Request) -> bool:
    client_host = request.client.host if request.client is not None else ""
    return client_host.lower() in {"127.0.0.1", "::1", "localhost", "testclient"}


def _auto_local_dashboard_auth_enabled(request: Request) -> bool:
    return (
        os.getenv("PROJECT_INVEST_AUTO_LOCAL_DASHBOARD_AUTH", "").strip().lower() == "true"
        and _is_loopback_request(request)
        and not get_container(request).settings.remote_auth_required
    )


def require_operational_access(request: Request) -> None:
    """Fail closed unless an explicitly configured bearer token authorizes an operation."""
    configured_token = get_container(request).settings.api_auth_token
    if configured_token is None:
        raise HTTPException(status_code=503, detail="Operational API controls are disabled.")

    authorization = request.headers.get("Authorization", "")
    scheme, _, supplied_token = authorization.partition(" ")
    if scheme.lower() != "bearer":
        supplied_token = ""
    if not supplied_token and (_auto_local_dashboard_auth_enabled(request) or get_container(request).settings.remote_auth_required):
        supplied_token = request.cookies.get(_LOCAL_AUTH_COOKIE, "")
    if not supplied_token:
        raise HTTPException(status_code=401, detail="Bearer authentication is required.")
    if not secrets.compare_digest(configured_token.get_secret_value(), supplied_token):
        raise HTTPException(status_code=403, detail="Invalid operational credentials.")


def local_page(request: Request, html: str) -> HTMLResponse:
    response = HTMLResponse(release_page(html), headers={"Cache-Control": "no-store"})
    token = get_container(request).settings.api_auth_token
    if _auto_local_dashboard_auth_enabled(request) and token is not None:
        response.set_cookie(key=_LOCAL_AUTH_COOKIE, value=token.get_secret_value(),
                            httponly=True, samesite="strict", path="/api")
    return response


install_atlas_routes(app, require_operational_access, local_page)
install_experiment_routes(app, require_operational_access, local_page)
from project_invest.api.remote import install_remote_auth
install_remote_auth(app, get_container, require_operational_access, _LOCAL_AUTH_COOKIE)

_rie_config = os.getenv("RIE_CONFIG")
if _rie_config and not settings.remote_auth_required:
    from project_invest.api.intelligence import configure
    if not configure(app, _rie_config):
        _rie_config = None


def _build_launch_hint(
    worker_running: bool,
) -> str:
    if worker_running:
        return "Standalone workers are running outside the API process."
    return (
        "API-only mode. Automatic research and trading loops are not running here. "
        "Use run-project-invest.cmd or python -m project_invest launch --host 127.0.0.1 --port 8000 "
        "for the full local stack."
    )


def resolve_interval(request: Request, requested_interval: str | None) -> str:
    if requested_interval:
        return requested_interval
    container = get_container(request)
    latest_report = container.storage.load_latest_report(stream="trading") or container.storage.load_latest_report(
        stream="research"
    )
    if latest_report is not None and latest_report.interval:
        return latest_report.interval
    return container.settings.trading_interval or container.settings.research_interval


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request) -> HTMLResponse:
    container = get_container(request)
    auto_local_auth = _auto_local_dashboard_auth_enabled(request) and container.settings.api_auth_token is not None
    return local_page(request, render_home(container.settings.app_name, auto_local_auth=auto_local_auth,
        remote_auth=container.settings.remote_auth_required,
        intelligence=bool(_rie_config and not settings.remote_auth_required and _is_loopback_request(request))))


@app.get("/api/runtime/release")
def running_release(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"revision": release_id()}


@app.get("/terminal", response_class=HTMLResponse)
async def detailed_terminal(request: Request):
    container = get_container(request)
    return local_page(request, render_dashboard(container.settings.app_name,
        auto_local_auth=_auto_local_dashboard_auth_enabled(request) and container.settings.api_auth_token is not None))


@app.get("/api/trading/insights")
def trading_insights(request: Request):
    from project_invest.services.trade_memory import closed_outcomes
    container = get_container(request)
    records = container.storage.load_trade_memory(limit=500)
    closed = closed_outcomes(records, _utc_now())
    report = container.storage.load_latest_report(stream="trading")
    statuses, status_error = _load_runtime_statuses(container)
    launcher = _runtime_component_view(statuses.get("launcher"), container.settings.worker_stale_seconds)
    return {"automatic_recovery": launcher["state"] == "running",
        "research_worker": _runtime_component_view(statuses.get("research_worker"), container.settings.worker_stale_seconds),
        "closed_trades": len(closed), "win_rate": sum(r.realized_pnl > 0 for r in closed)/len(closed) if closed else None,
        "worker": _runtime_component_view(statuses.get("trading_worker"), container.settings.worker_stale_seconds),
        "worker_status_error": status_error,
        "learning_note": "Outcome learning adjusts eligible strategy rankings after at least four closed trades in the same symbol/family. Open trades and future outcomes are excluded; risk gates still apply.",
        "last_cycle_at": report.finished_at if report else None,
        "research_snapshot_id": report.research_snapshot_id if report else None,
        "last_cycle_seconds": (report.finished_at-report.started_at).total_seconds() if report else None,
        "symbols_checked": len(report.results) if report else 0,
        "symbol_data_errors": report.symbol_data_errors if report else {},
        "interval_seconds": container.settings.trading_loop_seconds,
        "local_diagnostics": getattr(container.trading_lab, "last_cycle_diagnostics", {})}


@app.get('/api/strategies/catalog')
def algorithm_catalog(request: Request):
    from project_invest.services.strategy_catalog import CATALOG, catalog_entries
    report = get_container(request).storage.load_latest_report(stream="research")
    return {"algorithms": CATALOG, "strategies":catalog_entries(),
            "rounds":report.catalog_rounds if report else {},
            "observations":report.catalog_observations if report else {},
            "note":"Each research cycle tests one catalog variant per method and instrument. Walk-forward results include modeled costs."}


@app.get('/api/research/decision-evidence')
def decision_evidence(request: Request):
    container = get_container(request)
    ledger = getattr(container, "decision_evidence", None)
    if ledger is None:
        return {"enabled": False, "counts": {}, "episodes": [], "learning": [], "error": None}
    try:
        result = ledger.overview()
        contexts = {(item["decision"]["symbol"],item["decision"]["interval"],
                     item["decision"]["source"],item["decision"]["regime"]) for item in result["episodes"]}
        result["learning"] = [{"symbol": symbol, "regime": regime, **ledger.learning(symbol,interval,source,regime)}
                              for symbol,interval,source,regime in sorted(contexts)]
        report = container.storage.load_latest_report(stream="trading")
        return {**result, "enabled": True, "learning_enabled": container.settings.decision_evidence_learning_enabled,
                "error": getattr(report,"decision_evidence_error",None)}
    except (ValueError, OSError, sqlite3.Error) as exc:
        raise HTTPException(status_code=503, detail=f"Decision evidence could not be verified: {type(exc).__name__}") from exc


@app.get('/api/research/decision-evidence/{episode_id}/replay')
def replay_decision_evidence(episode_id: str, request: Request):
    if len(episode_id) != 64 or any(c not in '0123456789abcdef' for c in episode_id):
        raise HTTPException(status_code=422, detail="Invalid evidence identifier")
    container = get_container(request)
    ledger = getattr(container,"decision_evidence",None)
    if ledger is None:
        raise HTTPException(status_code=503, detail="Decision evidence is disabled")
    try:
        return ledger.replay(episode_id, container.signal_engine)
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(status_code=503, detail="Decision evidence storage is unavailable") from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Evidence record not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Evidence integrity or implementation does not match") from exc


@app.get('/api/strategies/readiness')
def strategy_readiness(request: Request):
    from project_invest.services.strategy_promotion import largest_win_dependent, without_largest_win
    container = get_container(request)
    report = container.storage.load_latest_report(stream='research')
    rows = []
    if report:
        for result in report.results:
            candidates = result.evolution.selection_candidates()
            assessments = [container.promotion_gate.assess(item) for item in candidates]
            eligible = sum(item.approved for item in assessments)
            holdouts = [e.holdout_metrics for e in result.evolution.promotion_finalists if e.holdout_metrics]
            known = [h for h in holdouts if h.rule_exits is not None]
            exit_summary = {
                "tested": len(holdouts),
                "unknown": len(holdouts) - len(known),
                "profitable_on_both": sum(h.total_return > 0 and h.rule_exits.pnl > 0 for h in known),
                "cutoff_dependent": sum(h.total_return > 0 and h.rule_exits.pnl <= 0 for h in known),
                "largest_win_dependent": sum(largest_win_dependent(h) for h in known),
                "profitable_without_best": sum(h.total_return > 0 and (without_largest_win(h) or 0) > 0
                                               for h in known),
            }
            trials = []
            for trial in result.evolution.regime_trials:
                verdict = container.promotion_gate.assess(trial)
                metrics = trial.validation_metrics
                trials.append({
                    "family": trial.genome.family.value,
                    "midpoint_exit": trial.genome.midpoint_exit,
                    "condition": trial.genome.entry_filter.value,
                    "validation_trades": metrics.trades if metrics else None,
                    "validation_return": metrics.total_return if metrics else None,
                    "rule_exit_return": metrics.rule_exits.total_return if metrics and metrics.rule_exits else None,
                    "rule_exit_trades": metrics.rule_exits.trades if metrics and metrics.rule_exits else None,
                    "holdout_return": trial.holdout_metrics.total_return if trial.holdout_metrics else None,
                    "eligible": verdict.approved,
                    "reason": verdict.reason,
                })
            rows.append({'symbol':result.symbol, 'eligible':eligible, 'candidates':len(candidates),
                'exit_summary': exit_summary,
                'regime_trials': trials,
                'family_finalists': [{'family': item.genome.family.value,
                    'validation_return': item.validation_metrics.total_return,
                    'validation_trades': item.validation_metrics.trades}
                    for item in result.evolution.family_finalists if item.validation_metrics],
                'reason':'Validated candidates available; waiting for an entry signal and risk approval.' if eligible else assessments[0].reason,
                'validation_trades': max((item.validation_metrics.trades for item in candidates if item.validation_metrics), default=0)})
    return {'symbols':rows,'required_validation_trades':container.settings.min_validation_trades,
        'next_step':'The research worker evaluates strategies when the host starts. Its first results appear here.' if not rows else 'Eligible strategies passed historical checks. A buy also needs a current entry signal and available risk capacity.'}


@app.get("/health")
async def health(request: Request) -> dict[str, object]:
    container = get_container(request)
    storage_error = None
    try:
        latest_research_report = container.storage.load_latest_report(stream="research")
        latest_trading_report = container.storage.load_latest_report(stream="trading")
    except Exception as exc:
        latest_research_report = None
        latest_trading_report = None
        storage_error = str(exc)
    resolved_symbols = getattr(request.app.state, "resolved_symbols", None) or resolve_symbols(
        container.settings.research_symbols,
        container.settings.use_market_universes,
        container.settings.market_universes,
    )
    resolved_groups = getattr(request.app.state, "resolved_groups", None) or resolve_symbol_groups(
        resolved_symbols,
        container.settings.symbol_groups,
        container.settings.symbol_group_size,
    )
    persisted_statuses, runtime_status_error = _load_runtime_statuses(container)
    research_status = _runtime_component_view(
        persisted_statuses.get("research_worker"), container.settings.worker_stale_seconds
    )
    trading_status = _runtime_component_view(
        persisted_statuses.get("trading_worker"), container.settings.worker_stale_seconds
    )
    jobs_status = _job_runtime_view(request, container)
    runtime_monitor = getattr(request.app.state, "runtime_monitor", None)
    monitor_status = runtime_monitor.snapshot() if runtime_monitor is not None else {
        "state": "unavailable",
        "error": "Runtime monitor is disabled.",
    }
    worker_last_error = storage_error or runtime_status_error
    if worker_last_error is None:
        for worker_status in (research_status, trading_status):
            if worker_status["last_error"]:
                worker_last_error = worker_status["last_error"]
                break
    worker_running = any(
        worker["state"] in {"starting", "running", "idle"} for worker in (research_status, trading_status)
    )
    return {
        "status": "degraded" if storage_error else "ok",
        "execution_mode": container.settings.execution_mode,
        "base_currency": container.settings.base_currency,
        "market_data_provider": container.settings.market_data_provider,
        "allow_mock_fallback": container.settings.allow_mock_fallback,
        "latest_report_provider": latest_research_report.provider if latest_research_report is not None else None,
        "latest_research_report_provider": latest_research_report.provider if latest_research_report is not None else None,
        "latest_trading_report_provider": latest_trading_report.provider if latest_trading_report is not None else None,
        "storage_backend": container.storage.backend_name,
        "research_symbols": resolved_symbols,
        "configured_symbols": container.settings.research_symbols,
        "symbol_groups": resolved_groups,
        "symbol_group_size": container.settings.symbol_group_size,
        "symbol_markets": symbol_market_map(resolved_symbols),
        "use_market_universes": container.settings.use_market_universes,
        "market_universes": container.settings.market_universes,
        "execution_markets": container.settings.execution_markets,
        "interval": container.settings.research_interval,
        "trading_interval": container.settings.trading_interval,
        "confirmation_intervals": container.settings.confirmation_intervals,
        "confirmation_short_window": container.settings.confirmation_short_window,
        "confirmation_long_window": container.settings.confirmation_long_window,
        "confirmation_min_trend_strength": container.settings.confirmation_min_trend_strength,
        "legacy_worker_running": False,
        "research_worker_running": research_status["state"] in {"starting", "running", "idle"},
        "trading_worker_running": trading_status["state"] in {"starting", "running", "idle"},
        "embedded_loops_enabled": False,
        "worker_launch_mode": "standalone",
        "automatic_worker_recovery": _runtime_component_view(persisted_statuses.get("launcher"), container.settings.worker_stale_seconds)["state"] == "running",
        "launch_hint": _build_launch_hint(worker_running),
        "embedded_worker_boot_status": "disabled",
        "worker_running": worker_running,
        "worker_last_error": worker_last_error,
        "runtime": {
            "updated_at": _utc_now(),
            "application": {
                "started_at": getattr(request.app.state, "started_at", None),
                "version": "0.1.0",
            },
            "monitor": monitor_status,
            "storage": {
                "state": "connected" if storage_error is None else "degraded",
                "backend": container.storage.backend_name,
                "error": storage_error,
            },
            "market_data": _market_data_view(container, resolved_symbols),
            "research_worker": research_status,
            "trading_worker": trading_status,
            "jobs": jobs_status,
        },
    }


@app.get("/api/runtime/status")
async def runtime_status(request: Request) -> dict[str, object]:
    """Detailed, non-secret status for the independently launched local processes."""
    return await health(request)


@app.get("/api/runtime/monitor")
async def runtime_monitor(request: Request) -> dict[str, object]:
    """Return the latest cached local telemetry; this endpoint never samples synchronously."""
    monitor = getattr(request.app.state, "runtime_monitor", None)
    if monitor is None:
        return {"state": "unavailable", "error": "Runtime monitor is disabled.", "metrics": {}}
    return monitor.snapshot()


@app.get("/api/jobs")
async def jobs(request: Request, limit: int = Query(default=20, ge=1, le=200)) -> dict[str, object]:
    container = get_container(request)
    if not _job_queue_available(container):
        return {"state": "unavailable", "supported": False, "jobs": [], "error": "Storage backend does not support durable jobs."}
    summary = summarize_jobs(container.storage, limit=limit)
    return {"state": "available", "supported": True, **summary}


@app.post("/api/jobs/research")
async def submit_research_job(request: Request, payload: ResearchJobRequest | None = None):
    require_operational_access(request)
    executor = getattr(request.app.state, "job_executor", None)
    if executor is None:
        raise HTTPException(status_code=503, detail="The LOCAL-LITE research executor is unavailable.")
    return executor.submit_research(
        compute_mode=payload.compute_mode if payload else None,
        symbols=payload.symbols if payload else None,
        purpose=payload.purpose if payload else "On-demand research cycle",
    )


@app.post("/api/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, request: Request):
    require_operational_access(request)
    executor = getattr(request.app.state, "job_executor", None)
    if executor is None:
        raise HTTPException(status_code=503, detail="The LOCAL-LITE research executor is unavailable.")
    job = executor.request_cancel(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Research job not found.")
    return job


@app.get("/api/config")
async def config_snapshot(request: Request) -> dict[str, object]:
    container = get_container(request)
    resolved_symbols = getattr(request.app.state, "resolved_symbols", None) or resolve_symbols(
        container.settings.research_symbols,
        container.settings.use_market_universes,
        container.settings.market_universes,
    )
    resolved_groups = getattr(request.app.state, "resolved_groups", None) or resolve_symbol_groups(
        resolved_symbols,
        container.settings.symbol_groups,
        container.settings.symbol_group_size,
    )
    return {
        "execution_mode": container.settings.execution_mode,
        "base_currency": container.settings.base_currency,
        "market_data_provider": container.settings.market_data_provider,
        "allow_mock_fallback": container.settings.allow_mock_fallback,
        "storage_backend": container.settings.storage_backend,
        "storage_cache_enabled": container.settings.storage_cache_enabled,
        "postgres_schema": container.settings.postgres_schema,
        "sentiment_provider": container.settings.sentiment_provider,
        "sentiment_data_root": str(container.settings.sentiment_data_root),
        "sentiment_min_intensity": container.settings.sentiment_min_intensity,
        "sentiment_confidence_boost": container.settings.sentiment_confidence_boost,
        "sentiment_confidence_penalty": container.settings.sentiment_confidence_penalty,
        "sentiment_reversal_block_threshold": container.settings.sentiment_reversal_block_threshold,
        "sentiment_memory_enabled": container.settings.sentiment_memory_enabled,
        "sentiment_memory_lookback": container.settings.sentiment_memory_lookback,
        "sentiment_memory_min_records": container.settings.sentiment_memory_min_records,
        "starting_capital": container.settings.starting_capital,
        "max_risk_per_trade": container.settings.max_risk_per_trade,
        "live_max_risk_per_trade": container.settings.live_max_risk_per_trade,
        "population_size": container.settings.population_size,
        "generations": container.settings.generations,
        "min_validation_sharpe": container.settings.min_validation_sharpe,
        "min_validation_return": container.settings.min_validation_return,
        "max_validation_drawdown": container.settings.max_validation_drawdown,
        "min_validation_trades": container.settings.min_validation_trades,
        "min_validation_profit_factor": container.settings.min_validation_profit_factor,
        "min_validation_win_rate": container.settings.min_validation_win_rate,
        "allow_payoff_validation": container.settings.allow_payoff_validation,
        "min_validation_trade_coverage": container.settings.min_validation_trade_coverage,
        "max_validation_return_gap": container.settings.max_validation_return_gap,
        "max_validation_sharpe_gap": container.settings.max_validation_sharpe_gap,
        "research_interval": container.settings.research_interval,
        "trading_interval": container.settings.trading_interval,
        "trading_lookback_bars": container.settings.trading_lookback_bars,
        "research_loop_enabled": container.settings.research_loop_enabled,
        "research_loop_seconds": container.settings.research_loop_seconds,
        "trading_loop_enabled": container.settings.trading_loop_enabled,
        "trading_loop_seconds": container.settings.trading_loop_seconds,
        "live_loop_enabled": container.settings.live_loop_enabled,
        "live_loop_seconds": container.settings.live_loop_seconds,
        "symbol_groups": resolved_groups,
        "symbol_group_size": container.settings.symbol_group_size,
        "use_market_universes": container.settings.use_market_universes,
        "market_universes": container.settings.market_universes,
        "execution_markets": container.settings.execution_markets,
        "research_symbols": resolved_symbols,
        "confirmation_intervals": container.settings.confirmation_intervals,
        "confirmation_lookback_bars": container.settings.confirmation_lookback_bars,
        "confirmation_short_window": container.settings.confirmation_short_window,
        "confirmation_long_window": container.settings.confirmation_long_window,
        "confirmation_min_trend_strength": container.settings.confirmation_min_trend_strength,
    }


@app.get("/api/universe")
async def universe(request: Request) -> dict[str, object]:
    container = get_container(request)
    resolved_symbols = getattr(request.app.state, "resolved_symbols", None) or resolve_symbols(
        container.settings.research_symbols,
        container.settings.use_market_universes,
        container.settings.market_universes,
    )
    return {
        "resolved": resolved_symbols,
        "symbol_markets": symbol_market_map(resolved_symbols),
        "markets": container.settings.market_universes,
        "use_market_universes": container.settings.use_market_universes,
        "available": {
            "NSE": default_nse_universe(),
            "NASDAQ": default_nasdaq_universe(),
            "NYSE": default_nyse_universe(),
            "CRYPTO": default_crypto_universe(),
            "FOREX": default_forex_universe(),
        },
    }


@app.post("/api/research/run")
async def run_research(request: Request, payload: ResearchRunRequest | None = None):
    """Compatibility route: enqueue research rather than running it in the HTTP request."""
    require_operational_access(request)
    executor = getattr(request.app.state, "job_executor", None)
    if executor is None:
        raise HTTPException(status_code=503, detail="The LOCAL-LITE research executor is unavailable.")
    return executor.submit_research(
        symbols=payload.symbols if payload and payload.symbols else None,
        purpose="Research cycle requested through the compatibility route",
    )


@app.post("/api/trading/run")
async def run_trading(request: Request, payload: ResearchRunRequest | None = None):
    from project_invest.storage.operation_lock import OperationBusyError
    require_operational_access(request)
    container = get_container(request)
    symbols = payload.symbols if payload and payload.symbols else None
    try:
        return await container.trading_lab.run_cycle(symbols)
    except HTTPException:
        raise
    except OperationBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Trading cycle failed: {exc}") from exc


@app.get("/api/research/latest")
async def latest_report(request: Request):
    container = get_container(request)
    report = container.storage.load_latest_report(stream="research")
    if report is None:
        raise HTTPException(status_code=404, detail="No research report available yet.")
    return report


@app.get("/api/research/reports/{report_id}")
def archived_research_report(report_id: UUID, request: Request):
    report = get_container(request).storage.load_archived_report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Research report not found.")
    return report


@app.get("/api/trading/latest")
async def latest_trading_report(request: Request):
    container = get_container(request)
    report = container.storage.load_latest_report(stream="trading")
    if report is None:
        raise HTTPException(status_code=404, detail="No trading report available yet.")
    return report


@app.get("/api/portfolio")
async def portfolio(request: Request):
    container = get_container(request)
    return container.execution_engine.get_portfolio()


@app.get("/api/portfolio/summary")
async def portfolio_summary(request: Request) -> dict[str, object]:
    container = get_container(request)
    return PortfolioSummaryService().build(
        portfolio=container.storage.load_portfolio(),
        history=container.storage.load_portfolio_history(),
        starting_capital=container.settings.starting_capital,
        base_currency=container.settings.base_currency,
    )


@app.get("/api/portfolio/history")
async def portfolio_history(request: Request, limit: int = Query(default=2_000, ge=1, le=10_000)):
    return get_container(request).storage.load_portfolio_history(limit=limit)


@app.get("/api/portfolio/chart", response_model=PortfolioChart, responses={
    304: {"description": "Chart representation unchanged"},
    503: {"description": "Saved history could not be read or verified"},
})
def chart_portfolio(request: Request,
                    observations: int = Query(2000, ge=1, le=10000, description="Most recent saved snapshots to analyze"),
                    max_points: int = Query(120, ge=8, le=600, description="Maximum number of plotted observations")):
    """Compute window-relative drawdown from every observation before reducing the display series."""
    container = get_container(request)
    try:
        history = container.storage.load_portfolio_history(limit=observations)
    except Exception as exc:
        raise HTTPException(503, "Saved portfolio history could not be read") from exc
    try:
        chart = portfolio_chart(history,
            container.settings.base_currency, max_points, max(60, 3 * container.settings.trading_loop_seconds))
        body = chart.model_dump_json().encode()
    except ValueError as exc:
        raise HTTPException(503, "Saved portfolio history is unavailable or invalid") from exc
    etag = '"' + hashlib.sha256(body).hexdigest() + '"'
    headers = {"ETag": etag, "Cache-Control": "private, no-cache", "Vary": "Authorization, Cookie"}
    validators = [tag.strip().removeprefix("W/") for tag in request.headers.get("if-none-match", "").split(",")]
    if "*" in validators or etag in validators:
        return Response(status_code=304, headers=headers)
    return Response(body, media_type="application/json", headers=headers)


@app.get("/api/positions")
async def positions(request: Request) -> list[dict[str, object]]:
    container = get_container(request)
    summary = PortfolioSummaryService().build(
        portfolio=container.storage.load_portfolio(),
        history=container.storage.load_portfolio_history(),
        starting_capital=container.settings.starting_capital,
        base_currency=container.settings.base_currency,
    )
    return summary["positions"]


@app.get("/api/data-quality")
async def data_quality(request: Request) -> dict[str, object]:
    container = get_container(request)
    resolved_symbols = getattr(request.app.state, "resolved_symbols", None) or resolve_symbols(
        container.settings.research_symbols,
        container.settings.use_market_universes,
        container.settings.market_universes,
    )
    interval = container.settings.trading_interval
    records = []
    for symbol in resolved_symbols:
        candles = container.storage.load_candles(symbol, interval, stage="processed")
        latest = candles[-1] if candles else None
        records.append(
            {
                "symbol": symbol,
                "interval": interval,
                "status": "available" if latest is not None else "unavailable",
                "latest_timestamp": latest.timestamp if latest is not None else None,
                "data_source": latest.data_source if latest is not None else None,
                "stored_bars": len(candles),
            }
        )
    return {
        "status": "available" if records and all(record["status"] == "available" for record in records) else "partial",
        "records": records,
        "note": "This endpoint reports stored data only. It does not fetch from a provider or claim real-time freshness.",
    }


@app.get("/api/research/compute-status")
async def compute_status(request: Request) -> dict[str, object]:
    container = get_container(request)
    jobs_status = _job_runtime_view(request, container)
    return {
        "local_backend": {
            "status": "available",
            "purpose": "LOCAL-LITE research jobs and paper-trading workers",
            "worker_topology": "single-concurrency durable queue",
            "profile": "LOCAL-LITE",
            "concurrency": container.settings.local_lite_concurrency,
            "job_timeout_seconds": container.settings.local_lite_job_timeout_seconds,
            "cpu_threshold_percent": container.settings.local_lite_cpu_threshold_percent,
            "memory_threshold_percent": container.settings.local_lite_memory_threshold_percent,
            "limits_note": "Resource values are monitoring thresholds; the executor does not kill processes or claim OS-enforced limits.",
        },
        "remote_backend": {
            "status": "not_configured",
            "name": "Cosmos",
            "message": "Remote compute is not configured. Scheduler, authentication, allocation, network, storage, and runtime details are required before integration.",
        },
        "jobs": jobs_status,
        "note": "Cosmos stays unavailable until an administrator confirms authentication, scheduler, allocation, storage, and network requirements.",
        "storage_backend": container.storage.backend_name,
    }


@app.get("/api/trades")
async def trades(request: Request, limit: int = Query(default=20, ge=1, le=200)):
    container = get_container(request)
    return container.storage.load_trades(limit=limit)


@app.get("/api/events")
async def events(request: Request, limit: int = Query(default=50, ge=1, le=500)):
    container = get_container(request)
    return container.storage.load_events(limit=limit)


@app.get("/api/trade-memory")
async def trade_memory(request: Request, limit: int = Query(default=100, ge=1, le=500)):
    container = get_container(request)
    return container.storage.load_trade_memory(limit=limit)


@app.get("/api/analytics/trade-memory")
async def trade_memory_summary(request: Request, limit: int = Query(default=500, ge=1, le=2000)):
    container = get_container(request)
    records = container.storage.load_trade_memory(limit=limit)
    return container.analytics.build_trade_memory_summary(records)


@app.get("/api/quotes")
async def market_quotes(request: Request):
    return request.app.state.quote_feed.snapshot()


@app.get("/api/market/target-frequency")
async def market_target_frequency(request: Request, query: Annotated[TargetQuery, Query()], response: Response):
    response.headers["Cache-Control"] = "no-store"
    history = request.app.state.target_history
    feed = request.app.state.quote_feed
    if history is None or query.symbol not in feed.symbols:
        raise HTTPException(422, "Select a configured Binance spot pair.")
    try:
        custom = query.start_at is not None
        step = timedelta(minutes=1 if custom else 5)
        if custom:
            now = _utc_now()
            minutes = int((query.end_at - query.start_at).total_seconds() / 60)
            if query.end_at <= now:
                low, high, final = await asyncio.wait_for(history.provider.target_extremes(
                    query.symbol, query.start_at, query.end_at), timeout=20)
                return {"actual": True, "symbol": query.symbol, "target": query.target, "low": low, "high": high,
                        "final_price": final, "forecast_at": query.start_at, "expires_at": query.end_at}
            if query.start_at <= now:
                raise HTTPException(422, "This window is already underway. Choose a future start or a completed window.")
            if query.end_at > now + timedelta(hours=4):
                raise HTTPException(422, "Choose an end time within the next four hours.")
            history = request.app.state.minute_history
        else:
            minutes = int(query.minutes)
        bars = await asyncio.wait_for(history.candles(query.symbol), timeout=45 if custom else 20)
        if not bars:
            raise HTTPException(503, "Waiting for completed Binance candles.")
        last_close = bars[-1].timestamp + step
        quote = feed.quotes.get(query.symbol)
        if not _usable_target_quote(quote, query.symbol, last_close) or query.symbol in feed.errors:
            # The display feed may be using another exchange during failover.
            quote = await asyncio.wait_for(history.provider.fetch_quote(query.symbol), timeout=3)
        if not _usable_target_quote(quote, query.symbol, last_close) or quote.observed_at >= last_close + step:
            raise HTTPException(503, "Waiting for a recent Binance trade for this pair.")
        if custom and query.start_at <= max(quote.observed_at, _utc_now()):
            raise HTTPException(422, "The start passed while loading data. Choose a later start.")
        result = await asyncio.to_thread(
            target_frequency, bars, query.symbol, quote.price, query.target, minutes, quote.observed_at,
            require_week=True, mode=query.mode, start_at=query.start_at,
        )
        memory = getattr(request.app.state, "target_memory", None)
        if memory is not None and result["forecast_method"] != "already_reached":
            market_time = await history.provider.verified_market_time()
            offset = market_time - _utc_now().timestamp()
            result = await asyncio.to_thread(memory.record, result, offset)
        return {**result, "reference_source": quote.source, "calculated_at": _utc_now()}
    except sqlite3.Error as exc:
        raise HTTPException(503, "Could not save the target check. Please retry.") from exc
    except (MarketDataProviderError, TimeoutError) as exc:
        raise HTTPException(503, str(exc) or "Historical candles timed out. Try again.") from exc
    except (httpx.HTTPError, ValueError, KeyError, IndexError, OverflowError) as exc:
        raise HTTPException(503, "Binance data could not be verified. Try again shortly.") from exc


@app.get("/api/market/automatic-targets")
async def automatic_targets(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    automatic = getattr(request.app.state, "automatic_targets", None)
    return await automatic.snapshot() if automatic else {"pairs": [], "as_of": _utc_now()}


@app.get("/api/market/target-result")
def market_target_result(request: Request, response: Response, forecast_id: UUID):
    response.headers["Cache-Control"] = "no-store"
    memory = getattr(request.app.state, "target_memory", None)
    result = memory.outcome(str(forecast_id)) if memory else None
    if result is None:
        raise HTTPException(404, "Unknown forecast.")
    return result


def _usable_target_quote(quote, symbol, last_close):
    if quote is None or quote.source != BinanceSpotProvider.name or quote.symbol != symbol:
        return False
    now = _utc_now()
    return (quote.currency == "USDT" and quote.market_state == "open"
            and quote.observed_at >= last_close
            and -3 <= (now - quote.observed_at).total_seconds() <= 15
            and -3 <= (now - quote.received_at).total_seconds() <= 15)


@app.get("/api/wallets")
async def wallet_balances(request: Request):
    return await request.app.state.wallet_watch.snapshot()


@app.post("/api/wallets")
def track_wallet(item: WatchAddress, request: Request):
    require_operational_access(request)
    try:
        request.app.state.wallet_watch.edit(item)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"saved": True}


@app.post("/api/wallets/remove")
def remove_wallet(item: WatchAddress, request: Request):
    require_operational_access(request)
    request.app.state.wallet_watch.edit(item, remove=True)
    return {"removed": True}


MarketSymbol = Annotated[str, Path(pattern=r"^[^/]+(/[^/]+)?$", description="Instrument symbol or BASE/QUOTE spot pair")]


@app.get("/api/market/{symbol:path}")
async def market_data(symbol: MarketSymbol, request: Request, interval: str | None = None):
    container = get_container(request)
    resolved_interval = resolve_interval(request, interval)
    candles = container.storage.load_candles(symbol, resolved_interval, stage="processed")
    return candles[-100:]


@app.get("/api/features/{symbol:path}")
async def features(symbol: MarketSymbol, request: Request, interval: str | None = None):
    container = get_container(request)
    resolved_interval = resolve_interval(request, interval)
    rows = container.storage.load_features(symbol, resolved_interval)
    return rows[-100:]


@app.get("/api/strategies/{symbol:path}")
async def strategies(symbol: MarketSymbol, request: Request):
    container = get_container(request)
    return container.storage.load_strategy_registry(symbol)


@app.get("/api/analytics/summary")
async def analytics_summary(request: Request):
    container = get_container(request)
    report = container.storage.load_latest_report(stream="research") or container.storage.load_latest_report(
        stream="trading"
    )
    orders = container.storage.load_trades(limit=20)
    return container.analytics.build_summary(report, orders)


@app.get("/api/analytics/learning")
async def learning_summary(request: Request):
    container = get_container(request)
    resolved_symbols = getattr(request.app.state, "resolved_symbols", None) or resolve_symbols(
        container.settings.research_symbols,
        container.settings.use_market_universes,
        container.settings.market_universes,
    )
    registries_by_symbol = {
        symbol: container.storage.load_strategy_registry(symbol)
        for symbol in resolved_symbols
    }
    return container.analytics.build_learning_summary(
        resolved_symbols,
        registries_by_symbol,
    )


@app.get("/api/trades/replay/{trade_id}")
async def trade_replay(trade_id: str, request: Request, interval: str | None = None):
    container = get_container(request)
    trades = container.storage.load_trades(limit=500)
    trade = next((item for item in trades if item.trade_id == trade_id), None)
    if trade is None:
        raise HTTPException(status_code=404, detail="Trade not found.")

    paired_trade = None
    if trade.action.value == "BUY":
        paired_trade = next(
            (
                item
                for item in trades
                if item.symbol == trade.symbol and item.action.value == "SELL" and item.timestamp > trade.timestamp
            ),
            None,
        )
    elif trade.action.value == "SELL":
        paired_trade = next(
            (
                item
                for item in reversed(trades)
                if item.symbol == trade.symbol and item.action.value == "BUY" and item.timestamp < trade.timestamp
            ),
            None,
        )

    resolved_interval = resolve_interval(request, interval)
    lookback_bars = (
        container.settings.lookback_bars
        if resolved_interval == container.settings.research_interval
        else container.settings.trading_lookback_bars
    )
    candles = container.storage.load_candles(trade.symbol, resolved_interval, stage="processed")
    if not candles:
        _, candles = await container.ingestion.ingest_symbol(
            trade.symbol,
            resolved_interval,
            lookback_bars,
        )
    features = container.storage.load_features(trade.symbol, resolved_interval)
    if not features:
        features = container.feature_engine.build_feature_rows(candles)
        container.storage.store_features(trade.symbol, resolved_interval, features)

    return {
        "symbol": trade.symbol,
        "trade": trade,
        "paired_trade": paired_trade,
        "candles": candles,
        "features": features,
    }
