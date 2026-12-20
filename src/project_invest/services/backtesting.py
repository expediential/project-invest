from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from datetime import date, timedelta, timezone
from math import fsum
from statistics import fmean, stdev
from project_invest.domain.quantity import floor_quantity

from project_invest.domain.models import (
    BacktestMetrics,
    BacktestResult,
    BacktestTrade,
    Candle,
    RuleExitStats,
    SignalAction,
    StrategyGenome,
)
from project_invest.services.strategy_signals import StrategySignalEngine
from project_invest.services.multi_timeframe import MultiTimeframeGate
from project_invest.services.risk import RiskManager


@dataclass
class _DayBaseline:
    day: date | None = None
    equity: float = 0.0


class BacktestingEngine:
    def __init__(
        self,
        signal_engine: StrategySignalEngine,
        slippage_bps: float,
        fee_bps: float,
        max_risk_per_trade: float,
        quantity_step: float = 1,
        periods_per_year: float = 252,
        close_only_exits: bool = False,
        hourly_gate: MultiTimeframeGate | None = None,
        risk_manager: RiskManager | None = None,
    ) -> None:
        self.signal_engine = signal_engine
        self.slippage_multiplier = slippage_bps / 10_000
        self.fee_multiplier = fee_bps / 10_000
        self.max_risk_per_trade = max_risk_per_trade
        self.quantity_step = quantity_step
        self.periods_per_year = periods_per_year
        self.close_only_exits = close_only_exits
        self.hourly_gate = hourly_gate
        self.risk_manager = risk_manager

    def run(
        self,
        symbol: str,
        candles: list[Candle],
        genome: StrategyGenome,
        initial_capital: float,
        trade_start_index: int | None = None,
    ) -> BacktestResult:
        result, _ = self._run_with_curve(symbol, candles, genome, initial_capital, trade_start_index)
        return result

    def _run_with_curve(self, symbol, candles, genome, initial_capital, trade_start_index=None):
        genome = self.signal_engine.normalize_genome(genome)
        equity_curve = [initial_capital]
        trades: list[BacktestTrade] = []
        cash = self._simulate(symbol, candles, genome, initial_capital, equity_curve, trades, trade_start_index)
        metrics = self._build_metrics(initial_capital, cash, equity_curve, trades)
        return BacktestResult(genome=genome, metrics=metrics, trades=trades), equity_curve

    def training_metrics(self, symbol, candles, genome, initial_capital):
        """Score both the liquidated account and the path without its unfinished trade."""
        result, curve = self._run_with_curve(symbol, candles, genome, initial_capital)
        if not result.trades or not result.trades[-1].cutoff_exit:
            return result.metrics, result.metrics
        # Long-only, one position at a time. Carry the pre-entry cash flat
        # through the same remaining bars rather than shortening the sample.
        entry = result.trades[-1].entry_time
        count = len(candles) - bisect_left(candles, entry, key=lambda bar: bar.timestamp)
        if not 0 < count < len(curve):
            raise ValueError("Cutoff entry is outside the training curve")
        cash = curve[-count-1]
        curve[-count:] = [cash] * count
        settled = self._build_metrics(initial_capital, cash, curve, result.trades[:-1])
        return result.metrics, settled

    def _simulate(
        self, symbol: str, candles: list[Candle], genome: StrategyGenome, cash: float,
        equity_curve: list[float], trades: list[BacktestTrade], trade_start_index: int | None = None,
        baseline: _DayBaseline | None = None,
    ) -> float:
        required_bars = self.signal_engine.required_bars(genome)
        if len(candles) < required_bars:
            return cash

        # Custom signal engines retain their public evaluation hook.
        signal_for_bar = self.signal_engine.generate_signal
        if getattr(signal_for_bar, "__func__", None) is StrategySignalEngine.generate_signal:
            signal_for_bar = self.signal_engine.signal_for_window

        position: dict[str, object] | None = None
        baseline = baseline or _DayBaseline()
        quarter = timedelta(minutes=15)
        allowed = self.hourly_gate.hourly_entries(candles) if self.hourly_gate else None
        warmup_start_index = max(0, required_bars - 1)
        entry_start_index = max(warmup_start_index, trade_start_index or warmup_start_index)

        for index in range(entry_start_index, len(candles)):
            candle = candles[index]
            if self.risk_manager:
                # Spot timestamps are bar opens. A 23:45 UTC bar is actionable
                # on the following day, including when it starts a new fold.
                day = (candle.timestamp.astimezone(timezone.utc) + quarter).date()
                if day != baseline.day:
                    baseline.day = day
                    exposure = float(position["quantity"]) * candle.close if position else 0.
                    baseline.equity = round(cash + exposure, 4)
            window = candles[max(0, index + 1 - required_bars): index + 1]

            if position is not None:
                exit_price = self._determine_exit_price(candle, position, genome)
                if exit_price is None:
                    exit_signal = signal_for_bar(genome, window, has_position=True)
                    if exit_signal.action == SignalAction.SELL:
                        exit_price = candle.close

                if exit_price is not None:
                    fill_price = exit_price * (1 - self.slippage_multiplier)
                    quantity = float(position["quantity"])
                    fee = fill_price * quantity * self.fee_multiplier
                    entry_cost = float(position["entry_cost"])
                    cash, pnl = self._settle(cash, entry_cost, fill_price * quantity - fee)
                    trades.append(
                        BacktestTrade(
                            symbol=symbol,
                            strategy_id=genome.strategy_id,
                            entry_time=position["entry_time"],
                            exit_time=candle.timestamp,
                            entry_price=float(position["entry_price"]),
                            exit_price=fill_price if self.risk_manager else round(fill_price, 4),
                            quantity=quantity,
                            pnl=pnl,
                            entry_notional=float(position["entry_quote"]) * quantity,
                            before_costs=(exit_price - float(position["entry_quote"])) * quantity,
                            return_pct=round(pnl / entry_cost if entry_cost else 0.0, 6),
                        )
                    )
                    position = None

            # A completed candle supports one decision. The final close liquidates
            # existing positions and offers no holding period for a new position.
            elif index < len(candles) - 1 and (allowed is None or allowed[index]):
                signal = signal_for_bar(genome, window, has_position=False)
                if signal.action == SignalAction.BUY:
                    fill_price = candle.close * (1 + self.slippage_multiplier)
                    if self.risk_manager:
                        # A single-symbol backtest is flat at entry. Paper sizing
                        # uses the quote, then charges slippage and fees on fills.
                        veto = self.risk_manager.loss_veto(equity_curve[0], cash, round(cash - baseline.equity, 4))
                        quantity = 0. if veto else self.risk_manager.entry_quantity(
                            cash, cash, 0., candle.close, genome, signal.confidence)
                        if fill_price * quantity * (1 + self.fee_multiplier) > cash:
                            quantity = floor_quantity(cash / (fill_price * (1 + self.fee_multiplier)),
                                                      self.quantity_step)
                    else:
                        quantity = self._position_size(cash, fill_price, genome, signal.confidence)
                    if quantity > 0:
                        fee = fill_price * quantity * self.fee_multiplier
                        total_cost = (fill_price * quantity) + fee
                        if total_cost <= cash:
                            if self.risk_manager:
                                total_cost = round(total_cost, 4)
                                cash = round(cash - total_cost, 4)
                            else:
                                cash -= total_cost
                            position = {
                                "entry_price": fill_price,
                                "entry_quote": candle.close,
                                "entry_cost": total_cost,
                                "entry_time": candle.timestamp,
                                "quantity": quantity,
                            }

            equity = cash + ((float(position["quantity"]) * candle.close) if position is not None else 0.0)
            equity_curve.append(round(equity, 4))

        if position is not None:
            last_candle = candles[-1]
            quantity = float(position["quantity"])
            fill_price = last_candle.close * (1 - self.slippage_multiplier)
            fee = fill_price * quantity * self.fee_multiplier
            entry_cost = float(position["entry_cost"])
            cash, pnl = self._settle(cash, entry_cost, fill_price * quantity - fee)
            trades.append(
                BacktestTrade(
                    symbol=symbol,
                    strategy_id=genome.strategy_id,
                    entry_time=position["entry_time"],
                    exit_time=last_candle.timestamp,
                    entry_price=float(position["entry_price"]),
                    exit_price=fill_price if self.risk_manager else round(fill_price, 4),
                    quantity=quantity,
                    pnl=pnl,
                    return_pct=round(pnl / entry_cost if entry_cost else 0.0, 6),
                    cutoff_exit=True,
                )
            )
            equity_curve[-1] = round(cash, 4)

        return cash

    def _settle(self, cash: float, debit: float, proceeds: float) -> tuple[float, float]:
        if self.risk_manager:
            credit = round(proceeds, 4)
            return round(cash + credit, 4), round(credit - debit, 4)
        return cash + proceeds, proceeds - debit

    def run_walk_forward(
        self,
        symbol: str,
        candles: list[Candle],
        genome: StrategyGenome,
        initial_capital: float,
    ) -> BacktestMetrics:
        genome = self.signal_engine.normalize_genome(genome)
        required = self.signal_engine.required_bars(genome)
        bounds = self._walk_forward_bounds(self._development_count(len(candles), required), required)
        if bounds is None:
            return self._empty_metrics(initial_capital)
        required_bars, test_size, initial_train_size, validation_end = bounds

        cash = initial_capital
        equity_curve = [cash]
        trades: list[BacktestTrade] = []
        train_end = initial_train_size
        options = {"baseline": _DayBaseline()} if self.risk_manager else {}

        while train_end < validation_end:
            test_end = min(validation_end, train_end + test_size)
            if validation_end - test_end < max(10, min(required_bars, 20)):
                test_end = validation_end

            # The first validation bar may fall partway through an hour.
            history = max(required_bars, 4 * self.hourly_gate.long_window + 3) if self.hourly_gate else required_bars
            warmup_start = max(0, train_end - history)
            segment = candles[warmup_start:test_end]
            cash = self._simulate(symbol, segment, genome, cash, equity_curve, trades,
                                  trade_start_index=train_end - warmup_start, **options)
            train_end = test_end

        return self._build_metrics(initial_capital, cash, equity_curve, trades)

    @staticmethod
    def _walk_forward_bounds(bar_count, required_bars):
        minimum_total_bars = max((required_bars * 2) + 20, 80)
        if bar_count < minimum_total_bars:
            return None

        test_size = max(required_bars, bar_count // 6, 30)
        initial_train_size = max(required_bars * 3, bar_count // 2, 90)
        # bar_count already excludes the final holdout. All remaining development
        # bars after the initial training window are eligible for validation.
        validation_end = bar_count
        initial_train_size = min(initial_train_size, validation_end - max(test_size, 15))
        if initial_train_size <= required_bars:
            return None
        return required_bars, test_size, initial_train_size, validation_end

    def initial_training_slice(self, candles: list[Candle], genome: StrategyGenome) -> list[Candle]:
        """Screening must end before the first validation fold, after holdout removal."""
        return candles[:self.initial_training_count(len(candles), genome)]

    @staticmethod
    def _development_count(bar_count, required_bars):
        return max(0, bar_count - max(required_bars, bar_count // 5, 20))

    def initial_training_count(self, bar_count: int, genome: StrategyGenome) -> int:
        required = self.signal_engine.required_bars(self.signal_engine.normalize_genome(genome))
        bounds = self._walk_forward_bounds(self._development_count(bar_count, required), required)
        return bounds[2] if bounds else 0

    def development_slice(self, candles: list[Candle], genome: StrategyGenome) -> list[Candle]:
        """Return data eligible for fitting/candidate comparison, excluding final holdout."""
        required_bars = self.signal_engine.required_bars(self.signal_engine.normalize_genome(genome))
        return candles[:self._development_count(len(candles), required_bars)]

    def _position_size(
        self,
        cash: float,
        fill_price: float,
        genome: StrategyGenome,
        confidence: float,
    ) -> float:
        desired_budget = cash * max(0.02, genome.risk_fraction * max(confidence, 0.25))
        quantity = floor_quantity(desired_budget / fill_price, self.quantity_step)
        per_share_risk = fill_price * max(genome.stop_loss_pct, 0.005)
        if per_share_risk <= 0:
            return max(0, quantity)

        risk_budget = cash * self.max_risk_per_trade
        capped_quantity = floor_quantity(risk_budget / per_share_risk, self.quantity_step)
        if capped_quantity <= 0:
            return 0
        return max(0, min(quantity, capped_quantity))

    def _determine_exit_price(
        self,
        candle: Candle,
        position: dict[str, object],
        genome: StrategyGenome,
    ) -> float | None:
        entry_price = float(position["entry_price"])
        stop_price = entry_price * (1 - genome.stop_loss_pct)
        target_price = entry_price * (1 + genome.take_profit_pct)
        if self.close_only_exits:
            # The crypto paper worker acts on completed closes. Do not give a
            # simulation fills at intrabar extrema that worker cannot observe.
            return candle.close if candle.close <= stop_price or candle.close >= target_price else None
        # The open precedes either intrabar extreme, even when both levels trade.
        if candle.open <= stop_price or candle.open >= target_price:
            return candle.open
        if candle.low <= stop_price:
            return stop_price
        if candle.high >= target_price:
            return target_price
        return None

    def _build_metrics(
        self,
        initial_capital: float,
        final_equity: float,
        equity_curve: list[float],
        trades: list[BacktestTrade],
    ) -> BacktestMetrics:
        total_return = (final_equity / initial_capital) - 1 if initial_capital else 0.0
        drawdown = self._max_drawdown(equity_curve)
        sharpe = self._sharpe_ratio(equity_curve)

        # Keep the existing all-in score, including losses on liquidation.
        # A genuine sell on the last bar remains an ordinary exit. Walk-forward
        # may have several forced liquidations, one at the end of each fold.
        exited = [t for t in trades if not getattr(t, "cutoff_exit", False)]
        quoted = all(getattr(t, "entry_notional", None) is not None and t.before_costs is not None for t in exited)
        realized = [t.pnl for t in exited]
        gains = [pnl for pnl in realized if pnl > 0]
        rule_exits = RuleExitStats(
            trades=len(realized), wins=len(gains), gross_profit=fsum(gains),
            gross_loss=-fsum(pnl for pnl in realized if pnl < 0),
            largest_win=max(gains, default=0.0), initial_capital=initial_capital,
            entry_notional=fsum(t.entry_notional for t in exited) if quoted else None,
            before_costs=fsum(t.before_costs for t in exited) if quoted else None,
        ) if initial_capital > 0 else None
        posted = [round(trade.pnl, 4) for trade in trades]
        wins = [pnl for pnl in posted if pnl > 0]
        losses = [pnl for pnl in posted if pnl < 0]
        win_rate = (len(wins) / len(trades)) if trades else 0.0
        gross_profit = sum(wins)
        gross_loss = abs(sum(losses))
        profit_factor = round(gross_profit / gross_loss, 6) if gross_loss else (None if gross_profit else 0.0)

        return BacktestMetrics(
            total_return=round(total_return, 6),
            sharpe_ratio=round(sharpe, 6),
            max_drawdown=round(drawdown, 6),
            win_rate=round(win_rate, 6),
            profit_factor=profit_factor,
            gross_profit=gross_profit,
            largest_win=max(wins, default=0.0),
            gross_loss=gross_loss,
            trades=len(trades),
            final_equity=round(final_equity, 4),
            rule_exits=rule_exits,
        )

    def _max_drawdown(self, equity_curve: list[float]) -> float:
        peak = equity_curve[0] if equity_curve else 0.0
        max_drawdown = 0.0
        for equity in equity_curve:
            peak = max(peak, equity)
            if peak == 0:
                continue
            max_drawdown = max(max_drawdown, (peak - equity) / peak)
        return max_drawdown

    def _sharpe_ratio(self, equity_curve: list[float]) -> float:
        if len(equity_curve) < 3:
            return 0.0

        returns = []
        for index in range(1, len(equity_curve)):
            previous = equity_curve[index - 1]
            current = equity_curve[index]
            if previous == 0:
                continue
            returns.append((current / previous) - 1)

        if len(returns) < 2:
            return 0.0

        volatility = stdev(returns)
        if volatility == 0:
            return 0.0
        return (fmean(returns) / volatility) * (self.periods_per_year ** 0.5)

    def _empty_metrics(self, initial_capital: float) -> BacktestMetrics:
        return BacktestMetrics(
            total_return=0.0,
            sharpe_ratio=0.0,
            max_drawdown=0.0,
            win_rate=0.0,
            profit_factor=0.0,
            trades=0,
            final_equity=round(initial_capital, 4),
        )
