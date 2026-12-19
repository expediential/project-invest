from __future__ import annotations

from statistics import fmean, pstdev

from project_invest.domain.models import Candle, SignalAction, StrategyFamily, StrategyGenome, TradeSignal


class StrategyLibrary:
    def required_bars(self, genome: StrategyGenome) -> int:
        if genome.family in (StrategyFamily.AROON, StrategyFamily.ROC, StrategyFamily.SMA_CROSS,
                             StrategyFamily.TWO_HORIZON_MOMENTUM):
            return genome.long_window + 1
        if genome.family in (StrategyFamily.CHAIKIN_MONEY_FLOW, StrategyFamily.CCI):
            return genome.long_window
        if genome.family == StrategyFamily.MACD:
            return genome.long_window * 3 + 9
        if genome.family == StrategyFamily.MEAN_REVERSION:
            return max(genome.long_window + 1, 20)
        if genome.family == StrategyFamily.BREAKOUT:
            return max(genome.long_window + 1, genome.breakout_lookback + 2, 20)
        return max(genome.long_window + 1, 15)

    def generate_signal(
        self,
        genome: StrategyGenome,
        candles: list[Candle],
        has_position: bool,
    ) -> TradeSignal:
        if genome.family == StrategyFamily.SMA_CROSS:
            short, long = genome.short_window, genome.long_window
            closes = [bar.close for bar in candles[-long-1:]]
            previous = fmean(closes[-short-1:-1]) - fmean(closes[:-1])
            current = fmean(closes[-short:]) - fmean(closes[1:])
            return self._direction_signal(genome, candles[-1], has_position,
                previous < 0 < current, previous > 0 > current,
                f"SMA {short}/{long} spread moved from {previous:+.5g} to {current:+.5g}.")
        if genome.family == StrategyFamily.TWO_HORIZON_MOMENTUM:
            close = candles[-1].close
            fast = close - candles[-genome.short_window-1].close
            slow = close - candles[-genome.long_window-1].close
            return self._direction_signal(genome, candles[-1], has_position,
                min(fast, slow) > 0, min(fast, slow) < 0,
                f"Price changes over {genome.short_window}/{genome.long_window} bars: {fast:+.5g}, {slow:+.5g}.")
        if genome.family in (StrategyFamily.ROC, StrategyFamily.CCI):
            return self._momentum_index_signal(genome, candles, has_position)
        if genome.family == StrategyFamily.AROON:
            return self._aroon_signal(genome, candles, has_position)
        if genome.family == StrategyFamily.CHAIKIN_MONEY_FLOW:
            return self._money_flow_signal(genome, candles, has_position)
        if genome.family == StrategyFamily.DONCHIAN:
            return self._donchian_signal(genome, candles, has_position)
        if genome.family == StrategyFamily.BOLLINGER:
            return self._bollinger_signal(genome, candles, has_position)
        if genome.family == StrategyFamily.MACD:
            return self._macd_signal(genome, candles, has_position)
        if genome.family == StrategyFamily.MEAN_REVERSION:
            return self._mean_reversion_signal(genome, candles, has_position)
        if genome.family == StrategyFamily.BREAKOUT:
            return self._breakout_signal(genome, candles, has_position)
        return self._trend_following_signal(genome, candles, has_position)

    @staticmethod
    def _direction_signal(genome, candle, has_position, enter, exit_position, reason):
        action = SignalAction.HOLD
        if not has_position and enter:
            action = SignalAction.BUY
        elif has_position and exit_position:
            action = SignalAction.SELL
        return TradeSignal(symbol=candle.symbol, strategy_id=genome.strategy_id, action=action,
                           confidence=0.7 if action != SignalAction.HOLD else 0.0, reason=reason)

    def _momentum_index_signal(self, genome, candles, has_position):
        period = genome.long_window
        if genome.family == StrategyFamily.ROC:
            anchor = candles[-period-1].close
            if anchor <= 0:
                return TradeSignal(symbol=candles[-1].symbol, strategy_id=genome.strategy_id,
                                   action=SignalAction.HOLD, confidence=0.0,
                                   reason="Rate of change requires a positive reference close.")
            value = (candles[-1].close - anchor) / anchor
            entry = value > 0
            reason = f"{period}-bar rate of change {value:+.2%}."
        else:
            prices = [(bar.high + bar.low + bar.close) / 3 for bar in candles[-period:]]
            offsets = [price - prices[-1] for price in prices]
            mean = fmean(offsets)
            deviation = fmean(abs(offset - mean) for offset in offsets)
            value = -mean / (0.015 * deviation) if deviation else 0.0
            entry = value > 100
            reason = f"{period}-bar CCI {value:+.2f}." if deviation else "CCI holds because typical price was constant."
        action = SignalAction.HOLD
        if has_position and value < 0:
            action = SignalAction.SELL
        elif not has_position and entry:
            action = SignalAction.BUY
        return TradeSignal(symbol=candles[-1].symbol, strategy_id=genome.strategy_id, action=action,
                           confidence=0.7 if action != SignalAction.HOLD else 0.0, reason=reason)

    def _aroon_signal(self, genome, candles, has_position):
        period = genome.long_window
        newest_first = candles[-period-1:][::-1]
        ages = range(period + 1)
        high_age = max(ages, key=lambda age: newest_first[age].high)
        low_age = min(ages, key=lambda age: newest_first[age].low)
        oscillator = 100 * (low_age - high_age) / period
        action = SignalAction.HOLD
        if not has_position and oscillator >= 50:
            action = SignalAction.BUY
        elif has_position and oscillator < 0:
            action = SignalAction.SELL
        return TradeSignal(symbol=candles[-1].symbol, strategy_id=genome.strategy_id, action=action,
            confidence=abs(oscillator)/100 if action != SignalAction.HOLD else 0,
            reason=f"Aroon {period}: high {high_age} bars ago, low {low_age} bars ago, oscillator {oscillator:+.1f}.")

    def _money_flow_signal(self, genome, candles, has_position):
        window = candles[-genome.long_window:]
        volume = sum(bar.volume for bar in window)
        action = SignalAction.HOLD
        confidence = 0.0
        reason = "Chaikin Money Flow unavailable: window has no reported volume."
        if volume > 0:
            flow = sum(((bar.close-bar.low) - (bar.high-bar.close)) / (bar.high-bar.low) * bar.volume
                       for bar in window if bar.high > bar.low) / volume
            if not has_position and flow > 0.05:
                action = SignalAction.BUY
            elif has_position and flow < -0.05:
                action = SignalAction.SELL
            if action != SignalAction.HOLD:
                confidence = min(1.0, abs(flow))
            reason = f"Chaikin Money Flow {genome.long_window}: {flow:+.3f} with volume {volume:g}."
        return TradeSignal(symbol=candles[-1].symbol, strategy_id=genome.strategy_id,
            action=action, confidence=confidence, reason=reason)

    def _donchian_signal(self, genome, candles, has_position):
        upper = max(bar.high for bar in candles[-genome.long_window-1:-1])
        prior = candles[-genome.short_window-1:-1]
        exit_level = min(bar.low for bar in prior)
        if genome.midpoint_exit:
            exit_level = (max(bar.high for bar in prior) + exit_level) / 2
        exit_name = "midpoint" if genome.midpoint_exit else "low"
        close = candles[-1].close
        action = (SignalAction.SELL if has_position and close < exit_level else
                  SignalAction.BUY if not has_position and close > upper else SignalAction.HOLD)
        return TradeSignal(symbol=candles[-1].symbol, strategy_id=genome.strategy_id,
            action=action, confidence=0.7 if action != SignalAction.HOLD else 0.0,
            reason=f"Donchian {genome.long_window}/{genome.short_window}: close {close:.4f}, prior high {upper:.4f}, "
                   f"exit {exit_name} {exit_level:.4f}. Current bar excluded from channels.")

    def _bollinger_signal(self, genome, candles, has_position):
        closes = [bar.close for bar in candles[-genome.long_window:]]
        mean, deviation = fmean(closes), pstdev(closes)
        buy = closes[-1] < mean - 2 * deviation
        sell = closes[-1] >= mean
        action = SignalAction.SELL if has_position and sell else SignalAction.BUY if not has_position and buy else SignalAction.HOLD
        return TradeSignal(symbol=candles[-1].symbol, strategy_id=genome.strategy_id, action=action,
            confidence=min(.9, abs(closes[-1]-mean)/(deviation or 1)/4),
            reason=f"Bollinger reversion: price {closes[-1]:.4f}, mean {mean:.4f}, lower band {mean-2*deviation:.4f}.")

    def _macd_signal(self, genome, candles, has_position):
        closes = [bar.close for bar in candles[-self.required_bars(genome):]]
        fast = slow = closes[0]
        line = 0.0
        signal = 0.0
        for value in closes[1:]:
            fast += 2/(genome.short_window+1)*(value-fast)
            slow += 2/(genome.long_window+1)*(value-slow)
            line = fast-slow
            signal += .2*(line-signal)  # Nine-period EMA signal line.
        action = SignalAction.SELL if has_position and line < signal else SignalAction.BUY if not has_position and line > signal and line > 0 else SignalAction.HOLD
        return TradeSignal(symbol=candles[-1].symbol, strategy_id=genome.strategy_id, action=action,
            confidence=min(.9, max(.1, abs(line-signal)/closes[-1]*100)),
            reason=f"MACD momentum: line {line:.4f}, signal {signal:.4f}.")

    def _trend_following_signal(
        self,
        genome: StrategyGenome,
        candles: list[Candle],
        has_position: bool,
    ) -> TradeSignal:
        closes = [candle.close for candle in candles]
        symbol = candles[-1].symbol
        short_ma = fmean(closes[-genome.short_window :])
        long_ma = fmean(closes[-genome.long_window :])
        spread = ((short_ma - long_ma) / long_ma) if long_ma else 0.0

        anchor_price = closes[max(0, len(closes) - genome.short_window)]
        momentum = ((closes[-1] / anchor_price) - 1) if anchor_price else 0.0
        confidence = min(0.99, max(0.05, abs(spread) * 16 + abs(momentum) * 8))

        bullish = (
            short_ma > long_ma * (1 + (genome.momentum_threshold / 28))
            and momentum >= max(0.0, genome.momentum_threshold * 0.08)
        )
        bearish = (
            short_ma < long_ma * (1 - (genome.momentum_threshold / 26))
            or momentum <= -max(0.0006, genome.momentum_threshold * 0.1)
        )

        if not has_position and bullish:
            return TradeSignal(
                symbol=symbol,
                action=SignalAction.BUY,
                confidence=round(confidence, 4),
                reason=f"Trend following buy on bullish crossover with {momentum:.2%} momentum.",
                strategy_id=genome.strategy_id,
            )

        if has_position and bearish:
            return TradeSignal(
                symbol=symbol,
                action=SignalAction.SELL,
                confidence=round(confidence, 4),
                reason=f"Trend following exit as crossover weakened to {momentum:.2%} momentum.",
                strategy_id=genome.strategy_id,
            )

        return TradeSignal(
            symbol=symbol,
            action=SignalAction.HOLD,
            confidence=round(confidence / 2, 4),
            reason="Trend following setup has no actionable edge right now.",
            strategy_id=genome.strategy_id,
        )

    def _mean_reversion_signal(
        self,
        genome: StrategyGenome,
        candles: list[Candle],
        has_position: bool,
    ) -> TradeSignal:
        closes = [candle.close for candle in candles]
        symbol = candles[-1].symbol
        current_close = closes[-1]
        short_ma = fmean(closes[-genome.short_window :])
        long_ma = fmean(closes[-genome.long_window :])
        rsi = self._rsi(closes, 14)
        deviation = ((current_close - short_ma) / short_ma) if short_ma else 0.0

        trend_ok = current_close >= long_ma * 0.9
        # Leave a gap between entry and recovery, even after crossover
        # produces nearby RSI thresholds.
        oversold = rsi is not None and rsi <= min(genome.rsi_entry_threshold + 10.0, genome.rsi_exit_threshold - 4.0)
        recovered = rsi is not None and rsi >= genome.rsi_exit_threshold
        entry_deviation = -max(0.0005, genome.mean_reversion_threshold * 0.25)
        confidence = min(
            0.99,
            max(
                0.05,
                abs(deviation) * 18
                + (max(0.0, (genome.rsi_entry_threshold - (rsi if rsi is not None else genome.rsi_entry_threshold)) / 25) * 1.8),
            ),
        )

        bullish = trend_ok and oversold and deviation <= entry_deviation
        # A pullback of 0.4% could trigger both a buy and a recovery exit
        # under the former 0.992 multiplier. Require an actual recovery.
        bearish = recovered or current_close >= short_ma

        if not has_position and bullish:
            return TradeSignal(
                symbol=symbol,
                action=SignalAction.BUY,
                confidence=round(confidence, 4),
                reason=f"Mean reversion buy with RSI {rsi:.1f} and {deviation:.2%} pullback.",
                strategy_id=genome.strategy_id,
            )

        if has_position and bearish:
            return TradeSignal(
                symbol=symbol,
                action=SignalAction.SELL,
                confidence=round(confidence, 4),
                reason=f"Mean reversion exit as price normalized with RSI {rsi:.1f}.",
                strategy_id=genome.strategy_id,
            )

        return TradeSignal(
            symbol=symbol,
            action=SignalAction.HOLD,
            confidence=round(confidence / 2, 4),
            reason="Mean reversion setup is waiting for a deeper or cleaner pullback.",
            strategy_id=genome.strategy_id,
        )

    def _breakout_signal(
        self,
        genome: StrategyGenome,
        candles: list[Candle],
        has_position: bool,
    ) -> TradeSignal:
        closes = [candle.close for candle in candles]
        volumes = [candle.volume for candle in candles]
        symbol = candles[-1].symbol
        current_close = closes[-1]
        lookback = genome.breakout_lookback
        prior_closes = closes[-lookback - 1 : -1]
        prior_volumes = volumes[-lookback - 1 : -1]
        breakout_level = max(prior_closes)
        average_volume = fmean(prior_volumes) if prior_volumes else 0.0
        volume_ratio = (volumes[-1] / average_volume) if average_volume else 0.0
        anchor_price = closes[max(0, len(closes) - genome.short_window)]
        momentum = ((current_close / anchor_price) - 1) if anchor_price else 0.0
        short_ma = fmean(closes[-genome.short_window :])

        breakout_distance = ((current_close - breakout_level) / breakout_level) if breakout_level else 0.0
        confidence = min(
            0.99,
            max(0.05, max(0.0, breakout_distance) * 40 + max(0.0, volume_ratio - 1) * 0.35 + abs(momentum) * 5),
        )

        bullish = (
            current_close >= breakout_level * (1 + (genome.breakout_buffer * 0.08))
            and volume_ratio >= max(0.7, genome.volume_confirmation * 0.5)
            and momentum >= max(0.0, genome.momentum_threshold / 8)
        )
        bearish = current_close < short_ma * 0.997 or momentum <= -max(0.0006, genome.momentum_threshold / 8)

        if not has_position and bullish:
            return TradeSignal(
                symbol=symbol,
                action=SignalAction.BUY,
                confidence=round(confidence, 4),
                reason=f"Breakout buy above {breakout_level:.2f} with {volume_ratio:.2f}x volume.",
                strategy_id=genome.strategy_id,
            )

        if has_position and bearish:
            return TradeSignal(
                symbol=symbol,
                action=SignalAction.SELL,
                confidence=round(confidence, 4),
                reason="Breakout exit as follow-through faded below the short trend filter.",
                strategy_id=genome.strategy_id,
            )

        return TradeSignal(
            symbol=symbol,
            action=SignalAction.HOLD,
            confidence=round(confidence / 2, 4),
            reason=("Breakout needs a positive historical volume baseline." if not average_volume else
                    "Breakout setup has not confirmed with enough price and volume expansion."),
            strategy_id=genome.strategy_id,
        )

    def _rsi(self, closes: list[float], window: int) -> float | None:
        if len(closes) <= window:
            return None

        deltas = [closes[index] - closes[index - 1] for index in range(len(closes) - window, len(closes))]
        gains = [delta for delta in deltas if delta > 0]
        losses = [-delta for delta in deltas if delta < 0]
        average_gain = sum(gains) / window if gains else 0.0
        average_loss = sum(losses) / window if losses else 0.0

        if average_loss == 0:
            return 100.0 if average_gain > 0 else 50.0
        relative_strength = average_gain / average_loss
        return 100 - (100 / (1 + relative_strength))
