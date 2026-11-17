"""Documented algorithm seeds; parameters are hypotheses, never approval labels."""

from project_invest.domain.models import StrategyFamily, StrategyGenome

CATALOG = [
    {
        "id": "sma-trend",
        "name": "Moving-average trend",
        "family": "trend_following",
        "source": "https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/sma",
    },
    {
        "id": "rsi-reversion",
        "name": "RSI pullback",
        "family": "mean_reversion",
        "source": "https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/RSI",
    },
    {
        "id": "channel-breakout",
        "name": "Price-channel breakout",
        "family": "breakout",
        "source": "https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-overlays/price-channels",
    },
    {
        "id": "bollinger-reversion",
        "name": "Bollinger band reversion",
        "family": "bollinger",
        "source": "https://www.bollingerbands.com/bollinger-bands",
    },
    {
        "id": "macd-trend",
        "name": "MACD momentum",
        "family": "macd",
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
