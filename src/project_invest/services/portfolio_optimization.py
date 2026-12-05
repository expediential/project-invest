from __future__ import annotations

from project_invest.domain.models import SymbolResearchResult


class PortfolioOptimizer:
    def recommend_allocations(self, results: list[SymbolResearchResult]) -> dict[str, float]:
        raw_scores: dict[str, float] = {}
        for result in results:
            metrics = result.evolution.champion.metrics
            if metrics is None:
                continue
            quality = max(result.evolution.champion.score, 0.0) + 0.05
            stability = max(0.05, 1 - metrics.max_drawdown)
            raw_scores[result.symbol] = quality * stability

        total = sum(raw_scores.values())
        return {
            symbol: round(score / total, 4)
            for symbol, score in sorted(raw_scores.items(), key=lambda item: item[1], reverse=True)
        }

