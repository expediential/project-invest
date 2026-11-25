# Private technical contribution and invention review

Date: 2026-11-18. Owner identified by the requester: Expediential. Human inventor identity and contribution record: **owner to establish and document; not inferred from copyright ownership or Git author names**.

## Concrete contribution implemented

Project Invest now has a prospective evidence lifecycle connecting its live paper checks to reproducible alternative-decision comparisons. It combines an input/implementation snapshot, transactional deduplication, one pending window per symbol/interval, entry strictly after recording, immutable first resolution, missing-data exclusion, doubled-cost diagnostics and context/version-isolated bounded ranking feedback. See [the implemented contract](DECISION_EVIDENCE.md).

The practical improvement over this repository's previous behavior is observable: it can collect and verify alternative-action evidence while the selected decision is HOLD, instead of learning only from filled trades or rerunning retrospectively selected candidates. Storage/capture failures do not resubmit orders. Frozen signals can be replayed independently of mutable current market caches. Tests establish these operational properties, not legal novelty or superior investment returns.

## Related work found in a preliminary search

| Reference | Overlap and limit of our claim |
| --- | --- |
| [Dudík, Langford and Li, Doubly Robust Policy Evaluation and Learning (2011)](https://arxiv.org/abs/1103.4601) | Evaluating alternative policies from logged data is established. This implementation is not a doubly robust estimator and does not have logged randomized propensities or its theoretical guarantees. |
| [Microsoft Research: Doubly robust off-policy evaluation with shrinkage (2020)](https://www.microsoft.com/en-us/research/publication/doubly-robust-off-policy-evaluation-with-shrinkage/) | Shrinkage and variance control in policy evaluation are established; our bounded heuristic is not asserted as a new statistical estimator. |
| [StockCharts: Donchian price channels](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-overlays/price-channels) | Textbook trading signals are established and are not the claimed technical contribution. |

The search was preliminary and non-exhaustive. Keyword searches of trading/counterfactual patent material did not establish a claim-level novelty conclusion. No freedom-to-operate opinion, patent-family search, prosecution-history review or claim chart has been completed. The specific integration may be worth evaluating, but the presence of multiple safeguards does not itself establish novelty or non-obviousness.

## Patent review considerations

[USPTO eligibility guidance](https://www.uspto.gov/web/offices/pac/mpep/s2106.html) distinguishes technical improvements from merely implementing abstract ideas on a computer. [India's Patents Act Section 3(k)](https://ipindia.gov.in/acts/patent-act-1970/section-3) excludes specified mathematical/business methods, computer programs per se and algorithms. A trading-learning algorithm cannot simply be labeled patentable by describing it as AI or adding a ledger. Applicable jurisdiction, claim substance and actual technical contribution require professional review.

The repository was public under MIT before becoming private on 2026-11-17. Earlier public code and disclosures remain part of the factual record; privacy does not undo them. New implementation is being kept in the existing private repository. [WIPO's Patent Drafting Manual](https://www.wipo.int/edocs/pubdocs/en/wipo-pub-867-23-en-wipo-patent-drafting-manual.pdf) discusses novelty, inventive step and pre-filing disclosure concerns. No patent application is prepared or filed by this change.

## Evidence still needed before claiming a defensible invention

**Chart engineering addendum.** The portfolio projection fixes a response budget, retains the window endpoints and both source observations of its worst observed drawdown, then selects equity minima and maxima in time buckets. Raw timestamps determine line breaks. In a synthetic 2,000-observation stress case with a brief decline, 112 plotted observations retained the full 17.14% drawdown. Taking every seventeenth observation in that case showed 0.25%. This comparison measures a deliberately constructed failure mode. The guarantee covers the worst decline among saved observations in the selected window. Other local movements can be omitted, and the feed cannot reveal losses between observations.

Selecting bucket extrema has established precedents in time-series visualization. The implementation and stress test provide material for a technical claim comparison. Novelty and patentability remain open. [Jugel et al., M4: A Visualization-Oriented Time Series Data Aggregation (VLDB, 2014)](https://www.vldb.org/pvldb/vol7/p797-jugel.pdf).

**Reproducing the chart inputs.** The source fingerprint starts with the ASCII string `project-invest/portfolio-equity/v1` and a newline. In capture-time and snapshot-ID order, append one compact, ASCII-escaped JSON array per line containing the ID, UTC capture time in ISO format with six fractional digits and the `+00:00` offset, and the equity's Python binary64 hexadecimal string. SHA-256 covers these bytes, including the final newline. The regression test varies the point budget, input ordering and timestamp offset, then changes one unplotted mark while the plotted points and worst decline stay identical. Only the final change alters the digest. This comparison assumes a trusted copy of the earlier fingerprint.

1. A human conception/contribution chronology and confirmation of ownership/assignment authority.
2. A patent professional's prior-art search and claim comparison in the intended jurisdictions, including the project's own earlier public releases.
3. Controlled comparisons against simpler implementations: capture/replay correctness, duplicate suppression, exclusion accuracy, storage/latency costs, and decision quality on untouched future data.
4. Ablations of the individual controls, disclosure of failure cases and long-running operational evaluation. Synthetic QA and passed tests cannot establish a market edge.

This document records a reviewable engineering contribution and its limits. It makes no assertion that the feature is unique worldwide, patentable, patent pending, or better than every competing product.
