"""Documented algorithm seeds; parameters are hypotheses, never approval labels."""

from project_invest.domain.models import StrategyFamily, StrategyGenome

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
]


def catalog_genomes():
    return [
        StrategyGenome(
            strategy_id=f"catalog-{item['id']}",
            family=StrategyFamily(item["family"]),
            short_window=12 if item["family"] == "macd" else 10,
            long_window=26 if item["family"] == "macd" else 20,
        )
        for item in CATALOG
    ]
