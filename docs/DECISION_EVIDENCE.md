# Prospective decision evidence

Implemented 2026-11-18. Method: `prospective-exposure-v1`. This is an engineering feature, not a claim of patentability, causal identification, or profitable trading.

## What runs automatically

Each fresh paper check can record an alternative-decision episode. The ledger freezes the chosen signal, position-presence context, regime, provider, candidate genomes, raw candidate actions, contemporaneous research approval flags, bounded input candles, input hash, cost assumptions and implementation fingerprint before future outcomes are known. One candidate per family is retained: the highest-ranked current research candidate when available, otherwise a catalog seed. Unapproved candidates can be observed but cannot become approved through this mechanism.

A transaction permits one pending episode per symbol/interval and deduplicates the decision candle. The next expected bar opening strictly after recording is the hypothetical entry. The horizon defaults to six bars. Later checks resolve the episode only when every expected bar has completed. Missing bars, a changed provider or changed evidence implementation exclude the window from learning. Overnight/session gaps can therefore exclude equity windows; no prices are filled forward to manufacture an outcome. The first valid resolution is retained; a later provider revision cannot silently rewrite it.

Signal calculation and input hashing occur before the capture worker obtains the database writer. The admission transaction repeats the identity and pending-window checks and rejects an attempt if another window for the same instrument and interval settled after the attempt began. The live admission clock determines the next eligible open. A backward clock or stale inputs end the attempt. The stored creation time is this admission sample.

## What is measured

The catalog now includes Aroon and Chaikin Money Flow. Research tunes their lookback windows, and each paper check can freeze the current best candidate for each family. The paper selector considers the overall leaderboard and the retained family finalists. The overview shows the active sample count needed before a family can receive a forward-evidence adjustment. The current default is eight active samples per matching context.

Each instrument has a 30-round research rotation. One round evaluates eight catalog strategies, one per family, and saves the IDs, data source, input timestamp and latest walk-forward measurements. A successful research report commits the measurements and next round together. An interrupted run retries its round. In the library, an unchecked strategy has no recorded result. A checked strategy with too little history has no validation return. These stored observations are research diagnostics. Paper selection considers candidates in the current research report, including its scheduled catalog trials. The forward ledger freezes at most one variant per family per window.

For ranking, four distinct closed paper positions sharing the strategy ID and instrument permit an ID-specific adjustment. Until then the worker uses completed-trade evidence pooled by family. It adds the prospective family adjustment once and caps the total adjustment at ±0.15 score points. A newer variant cannot inherit the individual track record of a different ID.

The 6 December admission and signal changes update the implementation fingerprint. Settled records from earlier builds remain available for inspection. Replay requires their matching build, and the current ranking starts a separate evidence sample. A pending record from the previous build is excluded when settlement reaches its window and detects the version change. These rules apply to prospective evidence. Paper fills and their receipts are stored separately.

When the primary refresh fails or returns an older latest bar than the cache, the paper worker defers settlement until a successful refresh or verified cache read. An outage alone cannot turn a pending window into a permanent exclusion. A recovered series still has to satisfy the original completion, source and implementation checks.

Every frozen action is mapped to a long-or-cash exposure. BUY is long; SELL is cash; HOLD preserves whether a position existed. Each long exposure is modeled as a new equal-notional position at the next bar's open and liquidated at the horizon close, with entry/exit fees and slippage. A second result doubles both costs. The selected posture and cash are comparison baselines.

This diagnostic does not simulate the full candidate trading policy, stops, portfolio sizing, market impact, partial fills, or actual position cost basis. It is not realized profit and does not modify portfolio balances or the order ledger. Hypothetical alternatives are not treated as additional completed trades. The method assumes price-taking exposure; it does not estimate how placing a different order would have changed the market.

## How evidence can affect later selection

Learning queries only resolved episodes whose resolution time is at or before the decision cutoff. Contexts are isolated by symbol, interval, regime, provider, horizon, fees, slippage and implementation fingerprint. Each query considers at most 200 recent episodes in that context. Non-overlapping windows reduce repeated counting; they do not prove statistical independence.

At least eight active long-exposure samples per family are required by default. Cash-like observations are displayed but do not count as profitable-entry evidence. A mean-return adjustment is reduced by a two-standard-error heuristic and sample-size shrinkage. Positive adjustments require a positive mean under doubled costs. Each family adjustment is bounded to ±0.05 score points and the sum with existing completed-trade feedback remains within ±0.15. These are ranking score adjustments, not probabilities, portfolio weights or calibrated confidence intervals. Validation, timeframe, freshness, market and risk gates remain independent; a ranking boost cannot authorize a rejected entry. Existing-position exit logic is unchanged.

Evidence settlement occurs during paper checks. A result settled after the current cycle began is not used until a subsequent cycle. If integrity or storage checks fail, the report records `decision_evidence_error`; unavailable shadow evidence supplies no adjustment, and ordinary paper operation remains available. No record is invented to hide failure.

## Interface and replay

The overview includes **Learning from alternatives** with pending/completed/excluded counts, active sample counts, adjustments and the latest comparison. It labels hypothetical outcomes and identifies the data source. Data remains under the account's data root in `decision_evidence/decisions.sqlite`.

- `GET /api/research/decision-evidence`: bounded recent episodes and context-specific learning summaries.
- `GET /api/research/decision-evidence/{id}/replay`: reruns all recorded candidate signals against frozen inputs and checks actions, reasons and confidence values. It creates no order or research job.

Checksums detect inconsistent record contents and indexed metadata. They are not signatures, external timestamps, a blockchain or proof against an attacker who can rewrite the database and its hashes. The implementation fingerprint covers the evidence and signal implementation files; it is not a complete dependency/environment attestation. Replay refuses a changed implementation instead of silently using new logic. Preserve the code revision and environment when archiving evidence.

The SQLite ledger is local to the configured data root even when primary storage uses PostgreSQL. Multiple hosts with different data roots do not share learning evidence. A shared-network-filesystem deployment is not verified. Existing single-owner paper-worker rules remain in effect. Read queries are bounded; long-term archive/retention policy remains an operator responsibility.

## Configuration

```dotenv
PROJECT_INVEST_DECISION_EVIDENCE_ENABLED=true
PROJECT_INVEST_DECISION_EVIDENCE_LEARNING_ENABLED=true
PROJECT_INVEST_DECISION_EVIDENCE_HORIZON=6
PROJECT_INVEST_DECISION_EVIDENCE_MIN_SAMPLES=8
```

Disable only `LEARNING_ENABLED` to collect comparisons without changing rankings. Disable `ENABLED` to turn the feature off entirely. Restart the launcher after updating. Existing history is not backfilled as though its decisions had been recorded prospectively.

## Verification

The full Windows regression suite passed 207 tests. New cases exercise exact replay, repeated and concurrent capture, restart persistence, no early outcomes or learning, missing bars, provider/implementation changes, scoped learning, doubled-cost rejection, corrupted decisions/outcomes/index timestamps, and actual paper-check/API integration without orders. A follow-up case confirms a corrupt ledger is surfaced in the cycle report while ordinary HOLD processing continues.

An isolated synthetic fixture completed eight episodes with eight exact signal replays. Median capture time was 27.36 ms and maximum 58.11 ms across those eight captures on this workstation. This small operational sample is not a performance guarantee or market benchmark. No real-money experiment or profitability validation was performed.
