"""Opt-in compute: respect scheduler allocations, and fail explicitly if CUDA is absent."""

import os
import sys
from math import frexp, ldexp
from statistics import fmean

from project_invest.services.strategy_library import StrategyLibrary


def process_pool_limit(workers):
    # ProcessPoolExecutor on Windows reserves handles within its 63-handle wait limit.
    return min(workers, 61) if sys.platform == "win32" else workers


def allocated_cpus():
    count = getattr(os, "process_cpu_count", os.cpu_count)() or 1
    if hasattr(os, "sched_getaffinity"):
        count = min(count, len(os.sched_getaffinity(0)))
    elif os.name == "nt":
        import psutil

        affinity = psutil.Process().cpu_affinity()
        if affinity:
            count = min(count, len(affinity))
    for key in ("SLURM_CPUS_PER_TASK", "PBS_NP", "NSLOTS"):
        if os.getenv(key):
            count = min(count, max(1, int(os.environ[key])))
    return max(1, count)


def _tensor_packages():
    # Import NumPy first. PyTorch caches a failed bridge initialization for
    # the life of the process, even after the package has been repaired.
    try:
        import numpy
    except (ImportError, OSError) as exc:
        raise RuntimeError(
            "GPU screening requires NumPy. Install the GPU dependencies in this environment "
            "and restart the host. See docs/CRYPTO_COMPUTE.md."
        ) from exc
    try:
        import torch
    except ImportError as exc:
        raise RuntimeError(
            "CUDA mode requires optional PyTorch. See docs/CRYPTO_COMPUTE.md for installation."
        ) from exc
    return numpy, torch


def cuda_info():
    numpy, torch = _tensor_packages()
    if not torch.cuda.is_available():
        raise RuntimeError(
            "CUDA mode requested but no allocated CUDA device is available"
        )
    # Check the bridge in both directions as well as the CUDA kernel.
    try:
        probe = torch.from_numpy(numpy.array([1., 2.], dtype=numpy.float64))
    except (RuntimeError, TypeError) as exc:
        raise RuntimeError("PyTorch could not read NumPy arrays. Repair the GPU environment and restart.") from exc
    result = probe.to("cuda").square().cpu()
    try:
        values = result.numpy()
    except (RuntimeError, TypeError) as exc:
        raise RuntimeError("PyTorch could not return a NumPy array. Repair the GPU environment and restart.") from exc
    if not numpy.array_equal(values, [1., 4.]):
        raise RuntimeError("CUDA screening preflight returned incorrect values.")
    return {
        "device": torch.cuda.get_device_name(0),
        "torch": torch.__version__,
        "numpy": numpy.__version__,
        "cuda": torch.version.cuda,
        "memory_bytes": torch.cuda.get_device_properties(0).total_memory,
    }


def screen_candidates(candles, genomes, fee_bps, slippage_bps, device="cuda", min_entries=0, entry_mask=None,
                      *, require_rule_exits=False):
    """Training-only indicator exposure screen, not the execution simulator or a promotion gate.

    Selected candidates still pass the ordinary cost-aware walk-forward simulator afterwards.
    Processing is chunked so the candidate count does not allocate unbounded GPU memory.
    With require_rule_exits, an unfinished position cannot improve the score or count
    toward sample support. This indicator proxy leaves stop and target simulation to CPU validation.
    """
    _, torch = _tensor_packages()

    if device == "cuda":
        cuda_info()
    if not candles or not genomes:
        return []
    if len(candles) < 2:
        raise ValueError("Candidate screening requires at least two candles")
    prices = [b.close for b in candles]
    close, highs, lows, volume = torch.tensor(
        [prices, [b.high for b in candles], [b.low for b in candles],
         [b.volume for b in candles]], dtype=torch.float64, device=device
    )
    returns = close[1:] / close[:-1] - 1
    rsi = torch.full_like(close, 50.)
    if len(close) > 14 and any(g.family == "mean_reversion" for g in genomes):
        changes = (close[1:] - close[:-1]).unfold(0, 14, 1)
        gains = changes.clamp_min(0).sum(1)
        losses = (-changes).clamp_min(0).sum(1)
        ratio = (gains / close.new_tensor(14)) / (losses / close.new_tensor(14))
        rsi[14:] = torch.where(gains + losses > 0, 100 - 100 / (1 + ratio), 50.)
    # A cumulative float sum can turn an exact SMA tie into a crossover.
    # Every binary64 price is an integer multiple of the smallest price's
    # unit in the last place. Accumulate in those units, then round once
    # before division, as statistics.fmean does in the execution engine.
    exponent = frexp(min(prices))[1] - 53
    scale = ldexp(1., -exponent) if -1023 <= exponent <= 0 else None
    units = None
    max_window = max(g.long_window for g in genomes)
    if scale and min(prices) > 0 and max(prices) * scale * max_window < 2**63:
        units = (close * scale).to(torch.int64)
    averages, deviations = {}, {}
    ranges = highs - lows
    money_flow = torch.where(ranges > 0, ((close - lows) - (highs - close)) / ranges, 0.0) * volume
    signal_windows = {}
    exact_families = {"aroon", "chaikin_money_flow", "roc", "cci"}
    typical = (highs + lows + close) / 3 if any(g.family == "cci" for g in genomes) else None
    confirmations = {}
    if any(g.entry_filter != "none" for g in genomes):
        confirms_up = torch.zeros_like(close, dtype=torch.bool)
        confirms_up[1:] = close[1:] > close[:-1]
        confirmations = {"positive_close":confirms_up, "upper_close":close > (highs+lows)/2}
        decline = torch.zeros_like(confirms_up)
        sideways = torch.zeros_like(confirms_up)
        decline[288:] = close[288:] < .96 * close[:-288]
        sideways[96:] = (close[96:] >= .98 * close[:-96]) & (close[96:] <= 1.02 * close[:-96])
        confirmations.update(after_decline=decline, range_bound=sideways)
        for key in ("above_volume", "expanding_range", "contracting_range"):
            mask = torch.zeros_like(close, dtype=torch.bool)
            if len(close) > 20:
                values = volume if key == "above_volume" else ranges
                prior = values[:-1].unfold(0,20,1).mean(1)
                current = values[20:]
                mask[20:] = (current > 0) & (current < prior) if key == "contracting_range" else current > prior
            confirmations[key] = mask

    def indicator_signals(family, period, fast=None):
        key = (family, period, fast)
        if key in signal_windows:
            return signal_windows[key]
        active = torch.zeros_like(close, dtype=torch.bool)
        exit_mask = torch.zeros_like(active)
        if family == "aroon" and len(close) > period:
            # Newest first makes the first extremum index its age, including ties.
            high_age = highs.unfold(0, period + 1, 1).flip([1]).argmax(1)
            low_age = lows.unfold(0, period + 1, 1).flip([1]).argmin(1)
            active[period:] = 2 * (low_age - high_age) >= period
            exit_mask[period:] = low_age < high_age
        elif family == "chaikin_money_flow" and len(close) >= period:
            total = volume.unfold(0, period, 1).sum(1)
            flow = money_flow.unfold(0, period, 1).sum(1)
            active[period-1:] = (total > 0) & (flow > 0.05 * total)
            exit_mask[period-1:] = (total > 0) & (flow < -0.05 * total)
        elif family == "roc" and len(close) > period:
            active[period:] = (close[:-period] > 0) & (close[period:] > close[:-period])
            exit_mask[period:] = (close[:-period] > 0) & (close[period:] < close[:-period])
        elif family == "cci" and len(close) >= period:
            windows = typical.unfold(0, period, 1)
            offsets = windows - windows[:, -1:]
            mean = offsets.mean(1)
            deviation = (offsets - mean[:, None]).abs().mean(1)
            active[period-1:] = (deviation > 0) & (-mean / (0.015 * deviation) > 100)
            exit_mask[period-1:] = (deviation > 0) & (mean > 0)
        elif family == "macd" and len(close) >= period * 3 + 9:
            # The scalar strategy resets both EMAs at the start of each window.
            # Express its line as a weighted sum of close changes, then apply
            # the nine-period signal EMA to each change's response.
            width = period * 3 + 8
            weights = []
            signal = 0.
            for age in range(1, width + 1):
                line = (1 - 2/(period+1))**age - (1 - 2/(fast+1))**age
                signal += .2 * (line - signal)
                weights.append((line, signal))
            lines = close.diff().unfold(0, width, 1) @ close.new_tensor(weights[::-1])
            active[width:] = (lines[:, 0] > 0) & (lines[:, 0] > lines[:, 1])
            exit_mask[width:] = lines[:, 0] < lines[:, 1]
        signal_windows[key] = active, exit_mask
        return active, exit_mask

    def rolling_mean(window):
        if window not in averages:
            mean = torch.zeros_like(close)
            if len(close) >= window:
                if units is not None:
                    sums = units.unfold(0, window, 1).sum(1)
                    mean[window - 1:] = sums.to(close.dtype) / scale / close.new_tensor(window)
                else:
                    # Very wide price ranges exceed the exact int64 sum budget.
                    mean[window - 1:] = close.new_tensor([
                        fmean(prices[i-window:i]) for i in range(window, len(prices)+1)])
            averages[window] = mean
        return averages[window]

    def rolling_std(window):
        if window not in deviations:
            std = torch.zeros_like(close)
            if len(close) >= window:
                std[window-1:] = close.unfold(0, window, 1).std(1, correction=0)
            deviations[window] = std
        return deviations[window]

    # Keep the time axis and reusable indicator series resident on the device.
    # Candidates in the same family share one expression over a matrix of bars.
    groups = {}
    for index, genome in enumerate(genomes):
        groups.setdefault(genome.family.value, []).append((index, genome))
    batch_size = max(1, min(256, 2_000_000 // len(candles)))
    bar_index = torch.arange(len(candles), device=device)
    if entry_mask is not None:
        if len(entry_mask) != len(candles):
            raise ValueError("Entry mask must match training candles")
        entry_mask = torch.tensor(entry_mask, dtype=torch.bool, device=device)
    channels = {}
    prior_volumes, momentum = {}, {}
    library = StrategyLibrary()
    unfiltered = torch.ones_like(close, dtype=torch.bool)
    cost = (fee_bps + slippage_bps) / 10000
    indices, scores = [], []
    for family, entries in groups.items():
        for start in range(0, len(entries), batch_size):
            batch = entries[start:start + batch_size]
            candidates = [g for _, g in batch]
            if family in {"trend_following", "breakout"}:
                for period in {g.short_window for g in candidates} - momentum.keys():
                    lag = period - 1
                    change = torch.zeros_like(close)
                    change[lag:] = close[lag:] / close[:-lag] - 1
                    momentum[period] = change
            if family in exact_families or family == "macd":
                signals = [indicator_signals(family, g.long_window, g.short_window if family == "macd" else None)
                           for g in candidates]
                active, exits = (torch.stack(group) for group in zip(*signals))
            elif family == "two_horizon_momentum":
                pairs = [(indicator_signals("roc", g.short_window), indicator_signals("roc", g.long_window))
                         for g in candidates]
                active = torch.stack([fast[0] & slow[0] for fast, slow in pairs])
                exits = torch.stack([fast[1] | slow[1] for fast, slow in pairs])
            elif family == "sma_cross":
                spreads = torch.stack([rolling_mean(g.short_window) - rolling_mean(g.long_window) for g in candidates])
                active = torch.zeros_like(spreads, dtype=torch.bool)
                active[:, 1:] = (spreads[:, :-1] < 0) & (spreads[:, 1:] > 0)
                exits = torch.zeros_like(active)
                exits[:, 1:] = (spreads[:, :-1] > 0) & (spreads[:, 1:] < 0)
            elif family == "bollinger":
                means = torch.stack([rolling_mean(g.long_window) for g in candidates])
                spread = torch.stack([rolling_std(g.long_window) for g in candidates])
                active = close < means - 2 * spread
                exits = close >= means
            elif family == "mean_reversion":
                short = torch.stack([rolling_mean(g.short_window) for g in candidates])
                long = torch.stack([rolling_mean(g.long_window) for g in candidates])
                threshold = close.new_tensor([max(.0005, .25 * g.mean_reversion_threshold) for g in candidates])
                ceiling = close.new_tensor([min(g.rsi_entry_threshold + 10, g.rsi_exit_threshold - 4)
                                            for g in candidates])
                active = ((close >= .9 * long) & (rsi <= ceiling[:, None])
                          & (close - short <= -short * threshold[:, None]))
                recovered = close.new_tensor([g.rsi_exit_threshold for g in candidates])
                exits = (rsi >= recovered[:, None]) | (close >= short)
            elif family in {"breakout", "donchian"}:
                windows = [g.long_window if family == "donchian" else g.breakout_lookback for g in candidates]
                values = highs if family == "donchian" else close
                required_windows = set(windows)
                if family == "donchian":
                    required_windows.update(g.short_window for g in candidates if g.midpoint_exit)
                for window in required_windows:
                    key = (family, window)
                    if key not in channels:
                        prior = torch.full_like(close, float("inf"))
                        if len(close) > window:
                            prior[window:] = values[:-1].unfold(0, window, 1).amax(1)
                        channels[key] = prior
                levels = torch.stack([channels[family, w] for w in windows])
                if family == "breakout":
                    for window in set(windows) - prior_volumes.keys():
                        baseline = torch.zeros_like(volume)
                        if len(volume) > window:
                            baseline[window:] = volume[:-1].unfold(0, window, 1).mean(1)
                        prior_volumes[window] = baseline
                    baseline = torch.stack([prior_volumes[w] for w in windows])
                    change = torch.stack([momentum[g.short_window] for g in candidates])
                    buffer = close.new_tensor([1 + .08 * g.breakout_buffer for g in candidates])
                    min_volume = close.new_tensor([max(.7, .5 * g.volume_confirmation) for g in candidates])
                    min_momentum = close.new_tensor([max(0, g.momentum_threshold / 8) for g in candidates])
                    active = ((close >= levels * buffer[:, None]) & (baseline > 0)
                              & (volume >= baseline * min_volume[:, None]) & (change >= min_momentum[:, None]))
                    short = torch.stack([rolling_mean(g.short_window) for g in candidates])
                    exits = (close < .997 * short) | (change <= -min_momentum.clamp_min(.0006)[:, None])
                else:
                    active = close > levels
                    for window in {g.short_window for g in candidates}:
                        if ("lower", window) not in channels:
                            prior = torch.full_like(close, -float("inf"))
                            if len(close) > window:
                                prior[window:] = lows[:-1].unfold(0, window, 1).amin(1)
                            channels["lower", window] = prior
                    exits = close < torch.stack([
                        (channels["lower", g.short_window] + channels[family, g.short_window]) / 2
                        if g.midpoint_exit else channels["lower", g.short_window]
                        for g in candidates])
            elif family == "trend_following":
                short = torch.stack([rolling_mean(g.short_window) for g in candidates])
                long = torch.stack([rolling_mean(g.long_window) for g in candidates])
                threshold = close.new_tensor([1 + g.momentum_threshold / 28 for g in candidates])
                active = short > long * threshold[:, None]
                change = torch.stack([momentum[g.short_window] for g in candidates])
                floor = close.new_tensor([max(0., g.momentum_threshold * .08) for g in candidates])
                active &= change >= floor[:, None]
                spread_limit = close.new_tensor([1 - g.momentum_threshold / 26 for g in candidates])
                reverse = close.new_tensor([max(.0006, g.momentum_threshold * .1) for g in candidates])
                exits = (short < long * spread_limit[:, None]) | (change <= -reverse[:, None])
            else:
                raise ValueError(f"Unsupported strategy family for candidate screening: {family}")

            warmup = bar_index.new_tensor([library.required_bars(g) - 1 for g in candidates])
            active &= bar_index >= warmup[:, None]
            if entry_mask is not None:
                active &= entry_mask
            if any(g.entry_filter != "none" for g in candidates):
                active &= torch.stack([unfiltered if g.entry_filter == "none" else confirmations[g.entry_filter]
                                       for g in candidates])
            # HOLD carries the previous position. Entry confirmations never cause
            # an exit. A prefix scan uses only signals known at the current bar.
            last_buy = torch.where(active, bar_index, -1).cummax(1).values
            last_sell = torch.where(exits, bar_index, -1).cummax(1).values
            positions = (last_buy[:, :-1] > last_sell[:, :-1]).to(close.dtype)
            previous = torch.nn.functional.pad(positions[:, :-1], (1, 0))
            net = positions * returns - (positions - previous).abs() * cost
            net[:, -1] -= positions[:, -1] * cost
            score = net.mean(1) / (net.std(1, correction=0) + 1e-12)
            if require_rule_exits or min_entries:
                # Repeated buy signals in a held position are one exposure.
                starts = positions > previous
            if require_rule_exits:
                # The last interval ends at the last close. A sell there is a
                # genuine exit even though no further return interval exists.
                unfinished = positions[:, -1].bool() & ~exits[:, -1]
                last_start = torch.where(starts, bar_index[:-1], -1).amax(1)
                tail = unfinished[:, None] & (bar_index[:-1] >= last_start[:, None])
                closed_net = net.masked_fill(tail, 0.)
                closed_score = closed_net.mean(1) / (closed_net.std(1, correction=0) + 1e-12)
                # Keep the all-in downside, including the cost of liquidating.
                score = torch.minimum(score, closed_score)
            if min_entries:
                count = starts.sum(1, dtype=close.dtype)
                if require_rule_exits:
                    count -= unfinished.to(close.dtype)
                support = (count / min_entries).clamp_max(1)
                score = score - (1 - support) * (score.clamp_min(0) + len(candles)**-.5)
            scores.append(score)
            indices.extend(i for i, _ in batch)

    ordered = [0.0] * len(genomes)
    for index, score in zip(indices, torch.cat(scores).cpu().tolist(), strict=True):
        ordered[index] = score
    return ordered
