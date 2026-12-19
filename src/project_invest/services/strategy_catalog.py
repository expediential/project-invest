"""Documented algorithm seeds; parameters are hypotheses, never approval labels."""

from project_invest.domain.models import EntryFilter, StrategyFamily, StrategyGenome


def family_first(ranked, family_of):
    """Give distinct families first access to a limited search budget."""
    first, remaining, seen = [], [], set()
    for item in ranked:
        family = family_of(item)
        (remaining if family in seen else first).append(item)
        seen.add(family)
    return first + remaining


CATALOG = [
    {
        "id": "donchian-20-10",
        "name": "Donchian channel 20/10",
        "family": "donchian",
        "source": "https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-overlays/price-channels",
        "rules": "Buy a close above the prior 20-bar high; exit below the prior 10-bar low. Excludes the current bar; long-only, with independent stops and risk limits.",
    },
    {
        "id": "sma-trend",
        "name": "Moving-average trend",
        "family": "trend_following",
        "rules": "10/20 simple moving-average trend with a momentum filter. A project variant, not an exact crossover-only system.",
        "source": "https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/sma",
    },
    {
        "id": "rsi-reversion",
        "name": "RSI pullback",
        "family": "mean_reversion",
        "rules": "14-bar simple-average RSI plus pullback/trend filters. Uses a rolling RSI variant, not Wilder smoothing.",
        "source": "https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/RSI",
    },
    {
        "id": "channel-breakout",
        "name": "Price-channel breakout",
        "family": "breakout",
        "rules": "Prior closing-price channel, momentum and volume filters. Distinct from the high/low Donchian strategy.",
        "source": "https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-overlays/price-channels",
    },
    {
        "id": "bollinger-reversion",
        "name": "Bollinger band reversion",
        "family": "bollinger",
        "rules": "20-bar mean and two population-standard-deviation bands; buy below the lower band, exit at the mean.",
        "source": "https://www.bollingerbands.com/bollinger-bands",
    },
    {
        "id": "macd-trend",
        "name": "MACD momentum",
        "family": "macd",
        "rules": "12/26 EMA MACD with a 9-period signal; buy positive MACD above signal, exit below signal. Momentum-state variant, not crossover-only.",
        "source": "https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/macd",
    },
    {
        "id": "aroon-25",
        "name": "Aroon trend strength",
        "family": "aroon",
        "source": "https://tulipindicators.org/aroon",
        "rules": "Over 25 periods, compare how recently price made its high and low. Enter when Aroon Up leads Down by at least 50 points. Exit when Down leads Up. Tied prices use the latest extreme.",
    },
    {
        "id": "chaikin-money-flow-20",
        "name": "Chaikin Money Flow",
        "family": "chaikin_money_flow",
        "source": "https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/cmf",
        "rules": "Weight each close's location within its candle by reported volume over 20 bars. Enter above +0.05 and exit below −0.05. A window with no volume produces a hold.",
    },
    {
        "id": "roc-20", "name": "Rate of Change momentum", "family": "roc",
        "source": "https://tulipindicators.org/roc",
        "rules": "Compare the close with the close 20 bars earlier. Enter on a positive return and exit on a negative return. An unchanged close holds.",
    },
    {
        "id": "cci-20", "name": "Commodity Channel Index trend", "family": "cci",
        "source": "https://tulipindicators.org/cci",
        "rules": "Measure typical price against its 20-bar mean using mean absolute deviation. Enter above +100 and exit below zero. A flat window holds.",
    },
    {
        "id": "sma-cross-10-20", "name": "Simple moving average crossover", "family": "sma_cross",
        "source": "https://kernc.github.io/backtesting.py/doc/examples/Quick%20Start%20User%20Guide.html",
        "rules": "Buy when the fast average crosses strictly from below to above the slow average. Exit on a downward cross. The public example reports long/short GOOG results. This variant trades long only.",
    },
    {
        "id": "two-horizon-momentum", "name": "Two-horizon price momentum", "family": "two_horizon_momentum",
        "source": "https://www.aqr.com/Insights/Datasets/Time-Series-Momentum-Original-Paper-Data",
        "rules": "Project adaptation of time-series momentum. Enter when price is higher over both lookbacks. Exit when either change turns negative. The original study used monthly futures returns. This variant uses spot candle closes.",
    },
]


FILTERS = {
    EntryFilter.NONE: "Family entry rule only",
    EntryFilter.ABOVE_VOLUME: "Volume above the previous 20-bar average",
    EntryFilter.EXPANDING_RANGE: "Range above the previous 20-bar average",
    EntryFilter.CONTRACTING_RANGE: "Positive range below the previous 20-bar average",
    EntryFilter.UPPER_CLOSE: "Close above the candle midpoint",
    EntryFilter.POSITIVE_CLOSE: "Close above the previous close",
}
# The first profile preserves existing seed IDs and their original parameters.
PROFILES = (("standard", None), ("fast", (4, 10)), ("short", (6, 15)),
            ("medium", (14, 34)), ("slow", (21, 55)))
CATALOG_ROUNDS = len(PROFILES) * len(FILTERS)


def intraday_regime_trials():
    """Fixed long-only 15m trials. Preserve existing catalog IDs and rotation."""
    controls = [
        StrategyGenome(strategy_id=f"spot-{family.value}-{fast}-{slow}-{rule.value}",
                       family=family, short_window=fast, long_window=slow, entry_filter=rule)
        for family, fast, slow, rule in (
            (StrategyFamily.SMA_CROSS, 16, 48, EntryFilter.AFTER_DECLINE),
            (StrategyFamily.DONCHIAN, 16, 96, EntryFilter.AFTER_DECLINE),
            (StrategyFamily.DONCHIAN, 16, 48, EntryFilter.RANGE_BOUND),
            (StrategyFamily.SMA_CROSS, 16, 96, EntryFilter.RANGE_BOUND),
        )
    ]
    # Keep the breakout, risk and lookbacks identical for the paired exit trial.
    decline = next(g for g in controls if g.family == StrategyFamily.DONCHIAN
                   and g.entry_filter == EntryFilter.AFTER_DECLINE)
    midpoint = decline.model_copy(update={"strategy_id": f"{decline.strategy_id}-midpoint", "midpoint_exit": True})
    return [*controls, midpoint]


def catalog_genomes(round_index: int = 0) -> list[StrategyGenome]:
    """One fixed, family-balanced page of the strategy catalog."""
    profile_index, filter_index = divmod(round_index % CATALOG_ROUNDS, len(FILTERS))
    profile, windows = PROFILES[profile_index]
    entry_filter = list(FILTERS)[filter_index]
    seeds = []
    for item in CATALOG:
        family = StrategyFamily(item["family"])
        short, long = windows or (12 if family == StrategyFamily.MACD else 10,
                                  {"macd":26, "aroon":25}.get(family.value,20))
        strategy_id = f"catalog-{item['id']}"
        if windows or entry_filter != EntryFilter.NONE:
            strategy_id += f"-{profile}-{entry_filter.value}"
        seeds.append(StrategyGenome(strategy_id=strategy_id, family=family, short_window=short,
            long_window=long, breakout_lookback=long if windows and family == StrategyFamily.BREAKOUT else 20,
            entry_filter=entry_filter))
    return seeds


def catalog_entries():
    entries = []
    for index in range(CATALOG_ROUNDS):
        for genome in catalog_genomes(index):
            entries.append({"id":genome.strategy_id, "family":genome.family.value,
                "profile":PROFILES[index // len(FILTERS)][0], "entry_filter":genome.entry_filter.value,
                "confirmation":FILTERS[genome.entry_filter], "parameters":genome.model_dump(mode="json")})
    return entries
