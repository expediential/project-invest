"""Deterministic, bounded research methods; never submits portfolio orders."""
import math
import random
from bisect import bisect_left
from datetime import datetime, timedelta
from statistics import fmean, median, stdev

from project_invest.domain.instruments import HistoricalBar, IST, RESOLUTIONS
from project_invest.services.market_time import EQUITY_PUBLICATION_LAG, sessions

METHOD_VERSION = "alpha-research-v1"


def bars_for(data, start, end):
    bars = [HistoricalBar.model_validate(b) for b in data["bars"]]
    if any(a.open_time >= b.open_time for a, b in zip(bars, bars[1:])):
        raise ValueError("Dataset must have strictly increasing unique observations")
    return [bar for bar in bars if start <= bar.open_time < end and bar.available_at <= end]


def metrics(curve, costs, exposure, periods):
    returns = [b / a - 1 for a, b in zip(curve, curve[1:])]
    vol = stdev(returns) if len(returns) > 1 else None
    downside = math.sqrt(fmean(min(r, 0.0) ** 2 for r in returns)) if len(returns) >= 30 else None
    peak, drawdown = curve[0], 0.0
    underwater = longest_underwater = 0
    for value in curve:
        peak = max(peak, value)
        underwater = underwater + 1 if value < peak else 0
        longest_underwater = max(longest_underwater, underwater)
        drawdown = max(drawdown, 1 - value / peak)
    return {"total_return": curve[-1] / curve[0] - 1, "max_drawdown": drawdown,
            "sharpe": fmean(returns) / vol * math.sqrt(periods) if vol and len(returns) >= 30 else None,
            "annualized_volatility": vol * math.sqrt(periods) if vol is not None and len(returns) >= 30 else None,
            "transaction_cost_fraction": costs, "mean_exposure": fmean(exposure) if exposure else None,
            "ending_drawdown": 1 - curve[-1] / peak, "longest_underwater_intervals": longest_underwater,
            "annualized_downside_deviation": downside * math.sqrt(periods) if downside is not None else None,
            "sortino": fmean(returns) / downside * math.sqrt(periods) if downside else None,
            "median_interval_return": median(returns) if returns else None,
            "worst_interval_return": min(returns, default=None), "best_interval_return": max(returns, default=None),
            "observations": len(returns), "annualization_periods": periods}


async def simulate(bars, start, end, kind, lookback, target_vol, fee_bps, slippage_bps, periods, checkpoint):
    cash, quantity, costs, traded_notional = 1.0, 0.0, 0.0, 0.0
    curve, exposure, points = [1.0], [], []
    fee, slip = fee_bps / 10000, slippage_bps / 10000
    for index, bar in enumerate(bars):
        if not start <= bar.open_time < end or bar.available_at > end:
            continue
        if index % 32 == 0:
            await checkpoint()
        # Only fully available preceding bars enter the decision. No same-open knowledge.
        history = []
        if kind != "buy_hold":
            history = [b for b in bars[max(0, index-lookback-2):index] if b.available_at < bar.open_time][-lookback:]
        weight = 1.0 if kind == "buy_hold" else 0.0
        if len(history) == lookback:
            closes = [b.close for b in history]
            if kind == "trend":
                weight = float(closes[-1] > fmean(closes))
            elif kind == "volatility":
                rv = stdev([math.log(b / a) for a, b in zip(closes, closes[1:])])
                weight = min(1.0, target_vol / rv) if rv else 0.0
        equity = cash + quantity * bar.open
        desired = equity * weight / bar.open
        change = desired - quantity
        if change > 0:
            fill = bar.open * (1 + slip)
            change = min(change, cash / (fill * (1 + fee)))
            cash -= change * fill * (1 + fee)
            costs += change * (fill - bar.open + fill * fee)
        elif change < 0:
            fill = bar.open * (1 - slip)
            cash -= change * fill * (1 - fee)
            costs += -change * (bar.open - fill + fill * fee)
        if change:
            traded_notional += abs(change) * fill
        quantity += change
        value = cash + quantity * bar.close
        curve.append(value)
        exposure.append(quantity * bar.close / value)
        points.append({"time": bar.available_at.isoformat(), "equity": value})
    if not points:
        raise ValueError("No observations in evaluation window")
    # End-window liquidation is part of the predeclared experiment, with costs.
    last_close = next(b.close for b in reversed(bars) if start <= b.open_time < end and b.available_at <= end)
    exit_cost = quantity * last_close * (slip + fee * (1 - slip))
    costs += exit_cost
    curve[-1] -= exit_cost
    points[-1]["equity"] = curve[-1]
    summary = metrics(curve, costs, exposure, periods)
    summary["traded_notional_per_initial_capital"] = traded_notional + quantity * last_close * (1 - slip)
    return {"metrics": summary, "equity_curve": points}


def _check_equity_sessions(spec, data, bars):
    if data["specification"]["interval"] != "1d":
        raise ValueError("Equity strategy experiments require daily sessions")
    remaining = {bar.open_time: bar for bar in bars}
    declared_missing = set(data.get("missing_sessions", []))
    # Specs are in UTC. Every session in the verified calendar opens and closes
    # on its named UTC date, including the special Saturday and Muhurat sessions.
    end_day = (spec.end - timedelta.resolution).date() + timedelta(days=1)
    for day, (opening, closing) in sessions(spec.start.astimezone(IST).date(), end_day):
        earliest = closing + EQUITY_PUBLICATION_LAG
        if opening < spec.start or earliest > spec.end:
            continue
        bar = remaining.pop(opening, None)
        if bar is None or day.isoformat() in declared_missing:
            raise ValueError(f"Missing equity session in experiment window: {day}")
        if bar.available_at < earliest:
            raise ValueError(f"Equity bar available before session publication: {day}")
    if remaining:
        raise ValueError("Unexpected equity observation outside the verified daily session grid")


async def strategy_report(spec, data, checkpoint):
    bars = bars_for(data, spec.start, spec.end)
    if not bars:
        raise ValueError("No observations in evaluation window")
    interval = data["specification"]["interval"]
    if data["instrument"]["asset_class"] == "equity":
        _check_equity_sessions(spec, data, bars)
        periods = 252
    else:
        seconds = RESOLUTIONS[interval]
        step = timedelta(seconds=seconds)
        first = datetime.fromtimestamp(math.ceil(spec.start.timestamp() / seconds) * seconds, spec.start.tzinfo)
        count = (spec.end - first) // step
        if len(bars) != count or any(bar.open_time != first + i * step or bar.available_at < bar.open_time + step
                                     for i, bar in enumerate(bars)):
            raise ValueError("Experiment window requires a complete sequence of closed crypto candles")
        periods = 365 * 86400 / seconds
    windows = {"train": (spec.start, spec.train_end), "validation": (spec.train_end, spec.validation_end),
               "test": (spec.validation_end, spec.end)}
    results = {}
    for name, (left, right) in windows.items():
        results[name] = await simulate(bars, left, right, spec.kind, spec.lookback, spec.target_vol,
                                      spec.fee_bps, spec.slippage_bps, periods, checkpoint)
    baseline = await simulate(bars, spec.validation_end, spec.end, "buy_hold", spec.lookback, spec.target_vol,
                              spec.fee_bps, spec.slippage_bps, periods, checkpoint)
    sensitivity = await simulate(bars, spec.validation_end, spec.end, spec.kind, spec.lookback, spec.target_vol,
                                 spec.fee_bps * 2, spec.slippage_bps * 2, periods, checkpoint)
    middle = spec.train_end + (spec.validation_end - spec.train_end) / 2
    folds = [await simulate(bars, left, right, spec.kind, spec.lookback, spec.target_vol,
                            spec.fee_bps, spec.slippage_bps, periods, checkpoint)
             for left, right in ((spec.train_end, middle), (middle, spec.validation_end))]
    reasons = []
    if any(result["metrics"]["observations"] < 30 for result in results.values()):
        reasons.append("Fewer than 30 observations in a chronological partition")
    if results["test"]["metrics"]["total_return"] <= baseline["metrics"]["total_return"]:
        reasons.append("No holdout outperformance over buy-and-hold")
    if sensitivity["metrics"]["total_return"] <= 0:
        reasons.append("Nonpositive holdout return under doubled costs")
    if any(fold["metrics"]["total_return"] <= 0 for fold in folds):
        reasons.append("Not positive across both forward validation folds")
    test_return = results["test"]["metrics"]["total_return"]
    comparison = {"excess_return_over_buy_hold": test_return - baseline["metrics"]["total_return"],
                  "return_lost_to_doubled_costs": test_return - sensitivity["metrics"]["total_return"]}
    return {"method_version": METHOD_VERSION, "partitions": results, "baseline": baseline, "holdout_comparison": comparison,
            "cost_sensitivity": sensitivity, "walk_forward_validation": folds,
            "candidate_count": 1, "validation": "rejected" if reasons else "manual_review",
            "rejection_reasons": reasons, "conclusion": "No automatic promotion; results describe simulation only.",
            "limitations": ["One predeclared candidate; no tuning or scaler fitting.",
              "Fractional long-only units; bar-open fills with fixed costs, no liquidity/order-book model.",
              "No claim of total-return equity prices or historical publication-time verification.",
              "Final holdout is reported once per specification; changing specs can still cause researcher overfitting."]}


def build_cross_rows(spec, datasets):
    equity = datasets["equity"]
    eq = bars_for(equity, spec.start, spec.end)
    by_day = {b.open_time.astimezone(IST).date(): b for b in eq}
    end_day = (spec.end - timedelta.resolution).date() + timedelta(days=1)
    expected = [(day, session) for day, session in sessions(spec.start.astimezone(IST).date(), end_day)
                if spec.start <= session[0] and session[1] + EQUITY_PUBLICATION_LAG <= spec.end]
    crypto = {name: bars_for(datasets[name], spec.start, spec.end) for name in ("btc", "eth")}
    opens = {name: [b.open_time for b in bars] for name, bars in crypto.items()}
    action_days = set(equity.get("corporate_action_dates", []))
    rows, omitted = [], []
    for index in range(1, len(expected)):
        day, (decision, closing) = expected[index]
        previous_day, (opening, closed) = expected[index - 1]
        if day not in by_day or previous_day not in by_day or str(day) in action_days:
            omitted.append({"date": str(day), "reason": "Missing adjacent session or corporate action"})
            continue
        target, previous = by_day[day], by_day[previous_day]
        if (previous.open_time != opening or target.open_time != decision
                or previous.available_at < closed + EQUITY_PUBLICATION_LAG
                or target.available_at < closing + EQUITY_PUBLICATION_LAG):
            omitted.append({"date": str(day), "reason": "Equity observation outside verified session timing"})
            continue
        if previous.available_at >= decision:
            omitted.append({"date": str(day), "reason": "Previous close unavailable at decision"})
            continue
        features, stamps = {}, []
        for name, bars in crypto.items():
            seconds = RESOLUTIONS[datasets[name]["specification"]["interval"]]
            # Include only full UTC bars during closure, available with assumed 60s delay before opening.
            left = math.ceil(closed.timestamp() / seconds) * seconds
            right = math.floor((decision.timestamp() - 60) / seconds) * seconds
            expected_count = int((right - left) / seconds)
            selected = bars[bisect_left(opens[name], datetime.fromtimestamp(left, closed.tzinfo)):
                            bisect_left(opens[name], datetime.fromtimestamp(right, closed.tzinfo))]
            if expected_count < 3 or len(selected) != expected_count or any(
                b.open_time.timestamp() != left + i * seconds
                or b.available_at < b.open_time + timedelta(seconds=seconds)
                or b.available_at + timedelta(seconds=60) >= decision
                for i, b in enumerate(selected)):
                break
            returns = [math.log(b.close / b.open) for b in selected]
            features[name + "_rv"] = math.sqrt(fmean([r*r for r in returns]))
            features[name + "_return"] = selected[-1].close / selected[0].open - 1
            stamps.append(max(b.available_at for b in selected) + timedelta(seconds=60))
        if len(features) != 4:
            omitted.append({"date": str(day), "reason": "Incomplete overnight crypto window"})
            continue
        rows.append({"decision_time": decision.isoformat(), "feature_available_at": max(stamps).isoformat(),
                     "target_available_at": target.available_at.isoformat(), **features,
                     "gap": target.open / previous.close - 1,
                     "absolute_gap": abs(target.open / previous.close - 1)})
    return rows, omitted


def correlation(x, y):
    if len(x) < 3:
        return None
    if len(x) != len(y):
        raise ValueError("Correlation requires paired observations")
    mx, my = fmean(x), fmean(y)
    dx, dy = [v - mx for v in x], [v - my for v in y]
    nx, ny = math.hypot(*dx), math.hypot(*dy)
    if not nx or not ny:
        return None
    estimate = math.fsum((a / nx) * (b / ny) for a, b in zip(dx, dy))
    return max(-1.0, min(1.0, estimate))


def quantile(values, fraction):
    ordered = sorted(values)
    rank = (len(ordered) - 1) * fraction
    lower, upper = math.floor(rank), math.ceil(rank)
    return ordered[lower] + (rank - lower) * (ordered[upper] - ordered[lower])


async def cross_report(spec, datasets, checkpoint):
    rows, omitted = build_cross_rows(spec, datasets)
    partitions = {name: [row for row in rows if left <= datetime.fromisoformat(row["decision_time"]) < right
                        and datetime.fromisoformat(row["target_available_at"]) <= right]
                  for name, left, right in (("train", spec.start, spec.train_end),
                      ("validation", spec.train_end, spec.validation_end), ("test", spec.validation_end, spec.end))}
    train, test = partitions["train"], partitions["test"]
    reasons = []
    if any(len(part) < 30 for part in partitions.values()):
        reasons.append("Fewer than 30 nonoverlapping NSE sessions in a chronological partition")
    report = {"method_version": METHOD_VERSION, "rows": rows, "omitted_sessions": omitted,
              "sample_sizes": {name: len(part) for name, part in partitions.items()}, "candidate_count": 1,
              "limitations": ["Association is not causation; no trading profitability claim.",
                "Historical provider revisions and assumed publication latency remain limitations.",
                "Five-session moving-block bootstrap only approximates dependence; nonstationarity may invalidate intervals.",
                "Four prespecified features, one target; Bonferroni family confidence 95%.",
                "Overnight windows do not overlap; weekends change their duration; RV is per-bar RMS log return.",
                "No extra lag/threshold search; changing specifications must be counted as further hypotheses."],
              "feature_definitions": {"rv": "RMS log(close/open) of full crypto bars within NSE closure",
                "return": "last close / first open - 1 during closure", "target": "absolute next-session open / previous close - 1"},
              "validation": "rejected", "rejection_reasons": reasons, "conclusion": "inconclusive", "associations": []}
    if not train or len(test) < 5:
        return report
    threshold = quantile([row["btc_rv"] for row in train], spec.event_quantile)
    event_train = [r["absolute_gap"] for r in train if r["btc_rv"] >= threshold]
    normal_train = [r["absolute_gap"] for r in train if r["btc_rv"] < threshold]
    if not event_train or not normal_train:
        reasons.append("Training threshold yields only one event group")
    base = fmean(r["absolute_gap"] for r in train)
    predictions = [fmean(event_train) if r["btc_rv"] >= threshold and event_train else
                   fmean(normal_train) if normal_train else base for r in test]
    event_test = [r["absolute_gap"] for r in test if r["btc_rv"] >= threshold]
    normal_test = [r["absolute_gap"] for r in test if r["btc_rv"] < threshold]
    report["event_study"] = {"training_threshold": threshold, "quantile": spec.event_quantile,
        "uncertainty": "Event-group means are descriptive; no separate event-effect significance claim. Small event groups are unstable.",
        "training_event_n": len(event_train), "training_nonevent_n": len(normal_train),
        "event_n": len(event_test), "nonevent_n": len(normal_test),
        "event_mean_absolute_gap": fmean(event_test) if event_test else None,
        "nonevent_mean_absolute_gap": fmean(normal_test) if normal_test else None,
        "test_baseline_mae": fmean(abs(r["absolute_gap"]-base) for r in test),
        "test_conditional_mae": fmean(abs(r["absolute_gap"]-p) for r, p in zip(test, predictions))}
    rng = random.Random(spec.seed)
    for feature in ("btc_rv", "eth_rv", "btc_return", "eth_return"):
        x, y = [r[feature] for r in test], [r["absolute_gap"] for r in test]
        estimates = []
        for iteration in range(500):
            if iteration % 25 == 0:
                await checkpoint()
            indices = []
            while len(indices) < len(test):
                start = rng.randrange(max(1, len(test)-4))
                indices.extend(range(start, min(start+5, len(test))))
            indices = indices[:len(test)]
            estimate = correlation([x[i] for i in indices], [y[i] for i in indices])
            if estimate is not None:
                estimates.append(estimate)
        interval = [quantile(estimates, .00625), quantile(estimates, .99375)] if len(estimates) >= 450 and len(test) >= 30 else None
        report["associations"].append({"feature": feature, "lag": "NSE closure to next opening", "n": len(test),
            "correlation": correlation(x,y), "bonferroni_block_interval": interval,
            "validation_correlation": correlation([r[feature] for r in partitions["validation"]],
                                                   [r["absolute_gap"] for r in partitions["validation"]])})
    report["descriptive_statistics"] = {name: {feature: {"mean": fmean(r[feature] for r in part),
        "sample_stdev": stdev([r[feature] for r in part]) if len(part) > 1 else None}
        for feature in ("btc_rv", "eth_rv", "btc_return", "eth_return", "absolute_gap")}
        for name, part in partitions.items() if part}
    if any(item["correlation"] is None for item in report["associations"]):
        reasons.append("Undefined correlation: insufficient variation in one or more variables")
    if not reasons:
        supported = any(item["bonferroni_block_interval"] and
                        (item["bonferroni_block_interval"][0] > 0 or item["bonferroni_block_interval"][1] < 0)
                        for item in report["associations"])
        report["conclusion"] = "exploratory_association" if supported else "unsupported"
        report["validation"] = "manual_review" if supported else "rejected"
        if not supported:
            reasons.append("No holdout correlation interval excludes zero after four-feature adjustment")
    return report
