# Phased Roadmap

## Phase 2 research increment — 2026-11-15

Implemented for a bounded 2025 historical scope: sourced NSE normal/special sessions, explicit historical availability assumptions, queued equity snapshots, a transactional evidence ledger, deduplicated specifications and unique attempts, deterministic three-strategy simulations, chronological/cost/benchmark checks, reproduction/comparison UI and the first BTC/ETH-to-RELIANCE opening-gap study. The real holdout study found no adjusted correlation interval excluding zero. See [Phase 2 evidence and scope](PHASE2_RESEARCH.md). Later-year calendars, sealed global holdout budgets, multi-asset robustness, event-effect inference and shared-worker leases remain incomplete; full production-grade Phase 2 completion is not claimed.

## ALPHA GRID increment — 2026-11-15

Milestone A crypto slice implemented: public Binance spot history, queued ingestion, persistent indexed cache, completed UTC bars, dataset fingerprints and working Market Atlas equity/crypto views. Live checks returned 24 hourly bars per BTC/ETH/SOL pair without gaps. NSE calendar contracts exist but verified holiday data and legacy equity availability migration remain unfinished. Milestone A is therefore partial. Milestones B–F, including experiment runners, cross-market significance studies, execution upgrades and multi-worker fencing remain planned. See [the delivery record](ALPHA_GRID.md).

## Phase Zero — Forensics and evidence baseline (completed)

Artifacts: implementation audit, dependency map, research risk register, this roadmap, and implementation log. Source changed only by adding documentation. Test execution is blocked until project dependencies are installed in an isolated environment; compilation passed.

Acceptance criteria: observed architecture and gaps are documented without claiming unverified behavior.

## Phase One — Stabilize paper-only operation

**In progress (2026-10-21):** paper-only startup validation, separate worker roles, protected cycle-triggering API routes, no mock fallback, point-in-time local sentiment, a candidate-validation holdout, strict paper-promotion blocking, fee-aware portfolio snapshots, and duplicate trade-id protection are implemented. Durable leases, atomic recovery, migrations, and full readiness checks remain acceptance blockers.

1. Enforce strict paper-only startup validation and remove production mock fallback.
2. Choose one worker topology; add durable cycle ownership and idempotency.
3. Add durable event/command transitions, reconciliation, and restart recovery.
4. Fix backtest execution semantics, metrics frequency, and strict split contracts before any strategy promotion.
5. Lock down remote control; introduce health/readiness, structured logs, and failure visibility.
6. Add a secret-free `.env.example`, correct deployment docs, migration baseline, and local/Postgres integration tests.

Acceptance criteria: no route/configuration can create live orders; provider/storage/staleness failures block entries; only one worker owns a cycle; a restart cannot duplicate/reconcile incorrectly; Phase One regression suite passes in an isolated environment.

## Phase Two — Reproducible experiments

**Partially implemented (2026-10-23):** LOCAL-LITE now persists research-job IDs, configuration, backend, queued/running/succeeded/failed/cancelled state, claims, heartbeats, timeout, cancellation request, and restart recovery. It intentionally does not yet provide experiment artifacts, code/data revision snapshots, equivalent-submission deduplication, or reproducibility guarantees. Do not add Cosmos dependency.

Acceptance criteria: equivalent submission deduplicates; a saved specification reproduces a completed local run; failed/cancelled/rejected runs are durable and explainable.

## Phase Three — Opportunity discovery

Start with verified NSE-only eligibility. Build explainable ranking components and a documented normalized/rule-based ranking procedure that can return zero candidates. Separate research from paper-execution eligibility.

Acceptance criteria: rankings expose components, timestamps, freshness, uncertainty, eligibility and rejection reasons; sensitivity tests and no-candidate tests pass.

## Phase Four — Controlled strategy research

Define a bounded strategy-family interface, registry lifecycle, parameter-search accounting, and baseline comparisons. Keep family choice, parameters, assets, and allocation separate.

Acceptance criteria: strategies cannot inspect final holdout data; registry states and promotion/demotion reasons are durable; evidence minimums prevent tiny-sample promotion.

## Phase Five — Realistic validation

Add frozen holdout, purged/embargoed time splits where justified, cost scenarios, robustness analysis, and documented annualization. Track the total search count.

Acceptance criteria: deterministic leakage tests, benchmark comparisons, and validation reports include costs, sample adequacy, uncertainty, and rejection reasons.

## Phase Six — Constrained allocation

Add allocator input contracts, hard risk limits independent of strategies/models, and baseline comparisons. Permit zero exposure for incomplete or uncertain inputs.

Acceptance criteria: concentration, covariance, liquidity, turnover, cost, and uncertainty constraints are enforced in integration tests.

## Phase Seven — Trade memory analytics and learning

First normalize decision/order/fill/position/exit/outcome records. Add descriptive analytics, then candidate Logistic Regression/tree baselines only when evidence thresholds are met. Use candidate → validation → shadow → paper promotion with rollback.

Acceptance criteria: no outcome field appears in decision inputs; unseen chronological evaluation and calibration reports exist; no automatic deployment from training.

## Phase Eight — Events and sentiment

Implement approved modular sources only, each with publication/observation/ingestion time, source health, licensing status, and as-of backtest behavior.

Acceptance criteria: availability-time tests prevent look-ahead; provider failure/freshness is visible and non-executable.

## Phase Nine — Optional Cosmos backend

Prerequisite: documented approved access, scheduler/runtime/storage/network/data policy verification. Then add generic queued backend followed by a thin Cosmos submission adapter; never let it affect trading availability or promote directly.

Acceptance criteria: local backend remains functional when Cosmos is unavailable; jobs have bounded resources, cancellation, logs, checksum, seed, and status.

## Phase Ten — Dashboard and observability

**In progress (2026-10-23):** the workstation includes bounded background local telemetry, optional truthful NVIDIA status, persistent LOCAL-LITE job status, and explicit empty/stale/unavailable states alongside portfolio and data views. Experiments, rankings, allocation, model/version metadata, readiness, replay, and remote-job telemetry remain unimplemented.

Incrementally expose experiments, rankings, allocation, health, memory, replay, and data quality with safe empty/error/stale states. Preserve API compatibility or version changes.

Acceptance criteria: dashboards distinguish simulated from realized results, expose decision explanations and data/model versions, and retain chart usability.

## Phase Eleven — Proven cleanup

Remove only components shown redundant by references, tests, and equivalent behavior. No architectural expansion without measured need.

Acceptance criteria: every deletion has a rationale, migration/rollback note, and passing regression coverage.
