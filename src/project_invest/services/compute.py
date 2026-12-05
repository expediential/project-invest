"""Opt-in compute: respect scheduler allocations, and fail explicitly if CUDA is absent."""

import os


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


def cuda_info():
    try:
        import torch
    except ImportError as exc:
        raise RuntimeError(
            "CUDA mode requires optional PyTorch. See docs/CRYPTO_COMPUTE.md for installation."
        ) from exc
    if not torch.cuda.is_available():
        raise RuntimeError(
            "CUDA mode requested but no allocated CUDA device is available"
        )
    # A real operation catches incompatible driver/wheel/architecture combinations.
    torch.ones(1, device="cuda").sum().item()
    return {
        "device": torch.cuda.get_device_name(0),
        "torch": torch.__version__,
        "cuda": torch.version.cuda,
        "memory_bytes": torch.cuda.get_device_properties(0).total_memory,
    }


def screen_candidates(candles, genomes, fee_bps, slippage_bps, device="cuda"):
    """Training-only indicator exposure screen, not the execution simulator or a promotion gate.

    All candidates still pass the ordinary cost-aware walk-forward simulator afterwards.
    Processing is chunked so the candidate count does not allocate unbounded GPU memory.
    """
    import torch

    if device == "cuda":
        cuda_info()
    if not candles or not genomes:
        return []
    if len(candles) < 2:
        raise ValueError("Candidate screening requires at least two candles")
    close = torch.tensor(
        [bar.close for bar in candles], dtype=torch.float64, device=device
    )
    returns = close[1:] / close[:-1] - 1
    sums = torch.cat(
        [torch.zeros(1, device=device, dtype=close.dtype), close.cumsum(0)]
    )
    squares = torch.cat(
        [torch.zeros(1, device=device, dtype=close.dtype), (close * close).cumsum(0)]
    )
    cache = {}
    highs = close.new_tensor([bar.high for bar in candles])
    lows = close.new_tensor([bar.low for bar in candles])
    volume = close.new_tensor([bar.volume for bar in candles])
    ranges = highs - lows
    money_flow = torch.where(ranges > 0, ((close - lows) - (highs - close)) / ranges, 0.0) * volume
    entry_windows = {}
    confirmations = {}
    if any(g.entry_filter != "none" for g in genomes):
        confirms_up = torch.zeros_like(close, dtype=torch.bool)
        confirms_up[1:] = close[1:] > close[:-1]
        confirmations = {"positive_close":confirms_up, "upper_close":close > (highs+lows)/2}
        for key in ("above_volume", "expanding_range", "contracting_range"):
            mask = torch.zeros_like(close, dtype=torch.bool)
            if len(close) > 20:
                values = volume if key == "above_volume" else ranges
                prior = values[:-1].unfold(0,20,1).mean(1)
                current = values[20:]
                mask[20:] = (current > 0) & (current < prior) if key == "contracting_range" else current > prior
            confirmations[key] = mask

    def indicator_entries(family, period):
        key = (family, period)
        if key in entry_windows:
            return entry_windows[key]
        active = torch.zeros_like(close, dtype=torch.bool)
        if family == "aroon" and len(close) > period:
            # Newest first makes the first extremum index its age, including ties.
            high_age = highs.unfold(0, period + 1, 1).flip([1]).argmax(1)
            low_age = lows.unfold(0, period + 1, 1).flip([1]).argmin(1)
            active[period:] = 2 * (low_age - high_age) >= period
        elif family == "chaikin_money_flow" and len(close) >= period:
            total = volume.unfold(0, period, 1).sum(1)
            flow = money_flow.unfold(0, period, 1).sum(1)
            active[period-1:] = (total > 0) & (flow > 0.05 * total)
        entry_windows[key] = active
        return active

    def moments(window):
        if window not in cache:
            mean = torch.zeros_like(close)
            std = torch.zeros_like(close)
            if len(close) >= window:
                mean[window - 1 :] = (sums[window:] - sums[:-window]) / window
                variance = (squares[window:] - squares[:-window]) / window - mean[
                    window - 1 :
                ] ** 2
                std[window - 1 :] = variance.clamp_min(0).sqrt()
            cache[window] = mean, std
        return cache[window]

    scores = []
    cost = (fee_bps + slippage_bps) / 10000
    for start in range(0, len(genomes), 128):
        exposures = []
        for genome in genomes[start : start + 128]:
            short, _ = moments(genome.short_window)
            long, std = moments(genome.long_window)
            family = genome.family.value
            if family == "bollinger":
                active = close < long - 2 * std
            elif family == "mean_reversion":
                active = close < short * (1 - genome.mean_reversion_threshold)
            elif family in {"breakout", "donchian"}:
                prior = torch.full_like(close, float("inf"))
                window = genome.long_window if family == "donchian" else genome.breakout_lookback
                values = highs if family == "donchian" else close
                if len(close) > window:
                    prior[window:] = values[:-1].unfold(0, window, 1).amax(1)
                active = close > prior * (1 + (0 if family == "donchian" else genome.breakout_buffer))
            elif family in {"aroon", "chaikin_money_flow"}:
                active = indicator_entries(family, genome.long_window)
            else:
                # MA spread is deliberately only a proxy for MACD in this screen.
                active = short > long * (1 + genome.momentum_threshold / 28)
            if family not in {"aroon", "chaikin_money_flow"}:
                active[: max(genome.long_window, genome.breakout_lookback)] = False
            if genome.entry_filter != "none":
                active = active & confirmations[genome.entry_filter]
            exposures.append(active.to(close.dtype))
        positions = torch.stack(exposures)[:, :-1]
        previous = torch.cat(
            [
                torch.zeros((len(exposures), 1), device=device, dtype=close.dtype),
                positions[:, :-1],
            ],
            dim=1,
        )
        net = positions * returns - (positions - previous).abs() * cost
        score = net.mean(1) / (net.std(1, correction=0) + 1e-12)
        scores.extend(score.cpu().tolist())
    return scores
