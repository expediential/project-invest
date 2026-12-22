"""Low-priority workstation reviews. Only a private notebook is writable."""
import asyncio
from contextlib import suppress
from hashlib import sha256
import json
import logging

from project_invest.domain.clock import utc_now
from .engine import Query
from .inference import Unavailable
from .outcomes import describe_experience, experience, verified_outcomes
from .review_history import compare, previous_review

log = logging.getLogger(__name__)


def review_question(stats, previous=None):
    if previous and previous["profitable"] > previous["profitable_without_best"]:
        return "Compare holdout returns and stress all strategies for dependence on the largest win and double costs."
    if previous and previous.get("erased_by_costs"):
        return "Compare holdout returns and stress all strategies for gains lost to costs and removing the largest win."
    if not stats["closed"] and previous and not previous["profitable"]:
        return "Compare holdout returns and stress all strategies for costs and removing the largest win."
    if not stats["closed"]:
        return "How robust is the strongest historical result to double costs and removing the largest win?"
    if stats["latest_net_usdt"] < 0 or stats["family_net_usdt"] < 0:
        return "Compare holdout returns and stress all strategies for double costs and removing the largest win."
    return "Compare holdout returns with the most recent paper check."


class AutomaticResearch:
    def __init__(self, engine, settings):
        self.engine = engine
        self.symbols = [s for s in dict.fromkeys(settings.research_symbols) if s.endswith("/USDT")]
        self.stale = settings.worker_stale_seconds
        self.max_age = settings.research_loop_seconds + settings.research_cycle_timeout_seconds
        self.cursor = 0
        self.results = {}
        self.status = {"state": "Waiting for the first research cycle.", "markets": self.results}
        engine.outcome_symbols = frozenset(self.symbols)

    def _inputs(self, symbol):
        storage = self.engine.storage
        workers = {s.component: s for s in storage.load_runtime_statuses()}
        launch = workers.get("launcher")
        research = workers.get("research_worker")
        trading = workers.get("trading_worker")
        now = utc_now()
        if (not launch or launch.state != "running" or not launch.started_at
                or not research or not trading
                or any(not 0 <= (now-w.heartbeat_at).total_seconds() <= self.stale
                       for w in (launch, research, trading))
                or any(not w.started_at or w.started_at < launch.started_at or w.last_error
                       or not w.last_success_at or w.last_success_at < w.started_at
                       for w in (research, trading))):
            raise Unavailable("Waiting for healthy research and paper workers.")
        if (research.state != "idle" or trading.state not in ("idle", "running")
                or (research.next_cycle_at and
                    (research.next_cycle_at-now).total_seconds() <= self.engine.policy.timeout_seconds)
                or any(j.status == "running" for j in storage.list_jobs())):
            raise Unavailable("Waiting for research capacity.")
        report = storage.load_latest_report(stream="research")
        check = storage.load_latest_report(stream="trading")
        if (not report or not report.report_id or not check or check.research_snapshot_id != report.report_id
                or not 0 <= (now-report.finished_at).total_seconds() <= self.max_age
                or not report.finished_at <= check.finished_at <= now
                or not 0 <= (now-check.finished_at).total_seconds() <= self.stale * 2
                or report.provider != "binance_public_spot" or check.provider not in ("binance_public_spot", "cache")
                or any(r.interval != "15m" or symbol in r.symbol_data_errors
                       or not any(x.symbol == symbol for x in r.results) for r in (report, check))):
            raise Unavailable("Waiting for a fresh paper check linked to this research.")
        # The paper worker can serve a cached bar. Verify its original feed and close time.
        order = next(x.latest_order for x in check.results if x.symbol == symbol)
        if (order.symbol != symbol or order.mode != "paper" or order.candle_source != report.provider
                or order.candle_interval != report.interval or not order.candle_at
                or not 900 <= (check.finished_at-order.candle_at).total_seconds() < 1800):
            raise Unavailable("Waiting for a verified completed Binance candle.")
        rows = verified_outcomes(storage, symbol, now)
        source = str(report.report_id)
        key = sha256(json.dumps([source, rows], allow_nan=False, sort_keys=True).encode()).hexdigest()
        return source, key, experience(rows)

    async def tick(self):
        if self.engine.pending or not self.symbols:
            self.status["state"] = "Waiting for the research queue."
            return
        symbol = self.symbols[self.cursor]
        self.cursor = (self.cursor + 1) % len(self.symbols)
        self.status.update(symbol=symbol, state="Checking paper evidence.")
        try:
            source, key, stats = await asyncio.to_thread(self._inputs, symbol)
            reviewed = await asyncio.to_thread(self.engine.book.reviewed_at, symbol, key)
            if not reviewed:
                if self.engine.pending:
                    return
                self.status["state"] = "Reviewing completed research."
                previous = await asyncio.to_thread(previous_review, self.engine, symbol, source)
                question = review_question(stats, previous)
                reply = await self.engine.ask(Query(symbol=symbol, question=question, profile="auto", budget="fast"),
                                              previous_review=previous)
                if (not reply.get("grounded") or reply["sources"]["S1"] != source
                        or reply.get("verified_paper_outcomes") != stats
                        or ("paper" in reply["tools"] and not reply["paper"].get("matches_research"))
                        or (await asyncio.to_thread(self._inputs, symbol))[1] != key):
                    raise Unavailable("Evidence changed or was inconclusive. Will retry.")
                comparison = compare(previous, reply["evidence"])
                body = "\n\n".join(filter(None, (describe_experience(stats), comparison, question, reply["answer"])))
                reviewed = await asyncio.to_thread(self.engine.book.record_review, symbol, key, source,
                                                   body, reply["model"])
                if reviewed:
                    log.info("Private review saved for %s with %d verified closes", symbol, stats["closed"])
                    self.status.update(last_model=reply["model"], last_review=symbol)
            self.results[symbol] = dict(closed=stats["closed"], reviewed_at=reviewed, source=source)
            self.status["state"] = "Up to date for this market."
        except Unavailable as error:
            self.status["state"] = str(error)
        except Exception as error:
            # The API and paper workers must survive a corrupt file or an offline model.
            log.warning("Private research deferred (%s)", type(error).__name__)
            self.status["state"] = "Review deferred. Check local evidence and notebook availability."

    async def run(self):
        while True:
            await self.tick()
            await asyncio.sleep(30)

    async def stop(self, task):
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
