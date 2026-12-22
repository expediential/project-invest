"""Rebuild prior findings from archived reports without trusting generated text."""
from uuid import UUID

from project_invest.services.strategy_promotion import without_largest_win
from .planning import cost_breakdown, coverage


def previous_review(engine, symbol, source):
    storage = engine.storage
    current = storage.load_latest_report(stream="research")
    if not current or str(current.report_id) != source:
        return None
    for reference in engine.book.prior_sources(symbol, source):
        try:
            key = UUID(reference)
            if key == current.report_id:
                continue
            prior = storage.load_archived_report(key, stream="research")
        except (ValueError, OSError, TypeError):
            continue
        if (not prior or prior.report_id != key or prior.provider != current.provider
                or prior.interval != current.interval or symbol in prior.symbol_data_errors
                or prior.finished_at.utcoffset() is None or prior.finished_at >= current.finished_at):
            continue
        row = next((x for x in prior.results if x.symbol == symbol), None)
        if row is None:
            continue
        measured = []
        for trial in row.evolution.promotion_finalists:
            metrics = trial.holdout_metrics
            if metrics is None:
                continue
            net = without_largest_win(metrics)
            if net is not None:
                measured.append((metrics.rule_exits, net))
        if measured:
            return dict(source=str(key), finished=prior.finished_at.isoformat(), tested=len(measured),
                        **cost_breakdown((x.before_costs, x.pnl) for x, _ in measured),
                        profitable=sum(x.pnl > 0 for x, _ in measured),
                        profitable_without_best=sum(net > 0 for _, net in measured))
    return None


def compare(previous, facts):
    current = coverage(facts["finalists"])
    if not previous:
        return ""
    before = f"{previous['profitable_without_best']}/{previous['tested']}"
    after = (f"{current['positive_without_best']}/{current['rule_exit_results']}"
             if current["rule_exit_results"] else "no measured exits")
    return (f"Profitable after removing the largest winning rule exit · previous {before}, "
            f"current {after}. Candidate sets can change and the periods may overlap. "
            f"Previous simulation {previous['source']}.")
