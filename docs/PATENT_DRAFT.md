# Private invention disclosure for patent review

**Working title** · Admission and replay of prospective decision windows under concurrent observation

**Revised 6 December 2026.** Project owner identified as Expediential. Filing status is unfiled. Human inventor names, individual contributions and conception dates await confirmation.

## Abstract

A worker captures a selected action and evaluates alternative actions against fixed observations while a second worker can continue writing to an evidence ledger. At admission, the first worker rechecks the ledger for conflicting windows and samples the clock after obtaining write access. It anchors a future window to the first observation boundary strictly after that clock sample. A settlement worker records an outcome or an exclusion against the admitted identity. Stored observations, candidate parameters and an implementation fingerprint support replay after restart. A separate consumer admits resolved observations to a bounded ranking adjustment according to their source, context and resolution time.

## Engineering problem

Suppose a worker decides to hold BTC and restarts before the next market bar closes. Running today's strategies against a revised historical cache tomorrow cannot establish what the original alternatives were. Two workers can also evaluate the same market instant twice. Counting both results gives that instant extra weight. Recording only fills leaves no evidence about alternatives during a hold.

## Implemented sequence

| Stage | Stored or checked information | Observable result |
| --- | --- | --- |
| Capture | Instrument, interval, decision candle, source, position context, selected action, candidates, bounded inputs, costs and implementation fingerprint | A transaction rejects a repeated decision identity or a second pending window for that instrument and interval. |
| Establish the future window | Capture time, bar grid and evaluation horizon | The hypothetical entry uses the first bar opening strictly after capture. |
| Settle | Expected completed bars, data source and implementation | A valid window receives one recorded outcome. Missing bars or an incompatible source or implementation produce an exclusion. |
| Replay | Stored input and outcome digests, frozen genomes and available matching implementation | Replay recomputes the candidate actions and reports whether they agree with the recorded actions. |
| Rank | Resolution cutoff, market context, sample count and doubled-cost results | Mature evidence can adjust a later ranking within a bounded range. A separate validation and risk decision controls any paper fill. |

For example, with a decision captured at 10:02 UTC on a 15-minute grid starting on the hour, the first eligible hypothetical entry is 10:15. With a six-bar horizon, the final required bar closes at 11:45. If one required bar is missing when the window is evaluated, the system records the exclusion and supplies no ranking sample from that window. These times illustrate the rule. They are not a reported trade.

## Scope for a claim discussion

### Illustrative claims for counsel review

1. A computer-implemented method for recording prospective decision evidence in a system having a capture worker, a settlement worker and a shared ledger, comprising (a) deriving a decision identity from a method identifier, instrument, observation interval and timestamp of a completed observation, (b) computing alternative actions from a bounded input series outside a ledger write transaction, (c) obtaining write access and checking for the decision identity, a pending window for the instrument and interval, or a window for the instrument and interval whose resolution followed the start of the capture attempt, (d) upon passing those checks, sampling an admission time, checking input freshness and storing the alternative actions, their replay inputs and an entry time at the first grid boundary strictly after admission, and (e) conditionally changing the pending record to a terminal state according to whether the expected completed observations cover the admitted window under the recorded source and implementation.
2. The method of claim 1, wherein the ledger enforces uniqueness of the decision identity and enforces uniqueness of the instrument and interval among pending records, and wherein the absence of a pending record after another worker settles its window is insufficient to admit a capture attempt that started before that settlement.
3. The method of claim 1, further comprising verifying a stored decision digest and input digest, verifying that the decision identity agrees with the recorded instrument, interval, method and observation time, and regenerating each recorded alternative using the recorded position context and a matching implementation to compare its action, reason and confidence with the stored values.
4. The method of claim 3, wherein an ingestion worker separately requests a completed decision observation and a sequence of shorter observations for the same instrument and venue, checks that the shorter observations cover the decision interval and reproduce its prices and volume, and binds both representations to the decision inputs by a digest. During replay, the system repeats the coverage, aggregation and digest checks using the retained shorter observations before comparing alternative actions.

### Example of a discrepancy at the decision boundary

Consider a 15-minute bar opening at 10:00 UTC. The system requests the three five-minute bars opening at 10:00, 10:05 and 10:10 for the same spot pair. The first open, maximum high, minimum low and last close must agree with the parent after numeric decoding. The sum of base-asset volume must agree within two binary64 steps at the parent volume. A matching close alone cannot conceal a missing middle bar or a different intraperiod high.

If a comparison fails, a paper exit that would otherwise meet its stop rule receives no fill from that observation. A later successful refresh can supply a new decision input. On success the fill receipt can identify the constituent bars used, and a captured alternative-decision record can reconstruct the check offline. This is corroboration within one venue. A common upstream error can appear in both resolutions. The digest provides a comparison against a trusted record rather than an exchange signature. [Reconstruction rule](../src/project_invest/domain/candle_witness.py) · [Paper exit and offline replay fixtures](../tests/test_candle_witness.py)

Candlestick rollups are established practice. The narrower question for prior-art review is whether earlier systems combine separate parent retrieval, execution gating on disagreement, retention of the exact constituents and later replay of the alternative actions from that admitted input. GPU batching is an implementation optimization. Filing status and inventorship remain open as stated above. [Timescale candlestick aggregation and rollup](https://www.tigerdata.com/docs/reference/toolkit/candlestick_agg/candlestick_agg)

### Timing and support for the claims

| Element | Behavior in the implementation | Discriminating check |
| --- | --- | --- |
| Admission clock, claim 1 | The worker samples UTC when the attempt begins and again inside the write transaction. The second sample sets the persisted creation time. A reversed clock or a candle older than three intervals at that sample ends the attempt. | On a five-minute grid, evaluation beginning at 12:00 and reaching admission at 12:05 selects the 12:10 open. A stale input or backward clock creates no row. |
| Settled-window conflict, claims 1 and 2 | The write transaction repeats the preliminary read and compares prior resolution times to the attempt start. | Pause worker A during signal calculation. Worker B admits and settles a newer window for the same instrument. When A resumes, the ledger retains one settled record and zero pending records. |
| Replay and identity, claim 3 | The reader recomputes the decision identity from digest-checked payload fields before using the record. A terminal row must carry its outcome. | Change only the primary key of a settled fixture, or remove its outcome. Reading the record reports an integrity error. |

The admission timestamp identifies the clock read inside the transaction. It does not measure when a disk flush finishes or synchronize independent machine clocks. The concurrency fixture provides an ordering test on a shared SQLite database. It provides no measurement of cluster-wide throughput. [Capture, settlement and replay implementation](../src/project_invest/services/decision_evidence.py) · [Timing and concurrency fixtures](../tests/test_decision_evidence.py)

SQLite already documents single-writer transactions and conditional uniqueness. The prior-art question for review is whether an earlier system teaches their combination with the two clock readings, the settled-window conflict check, prospective grid alignment and reproducible alternative actions. The claims above are working language for that comparison. The existing related-work review remains preliminary. [SQLite transactions](https://www.sqlite.org/lang_transaction.html) · [SQLite partial indexes](https://www.sqlite.org/partialindex.html) · [Invention review](INVENTION_REVIEW.md)

### Reproducible embodiment

Consider the two-bar test fixture on a five-minute grid. It uses fixed input candles and a temporary SQLite database. The observable behavior at each step is as follows.

| Worker action in the fixture | Observation an independent reviewer can check |
| --- | --- |
| Capture a HOLD at 12:00 UTC. Submit the same capture again, then submit a new decision while the observation window is open. | The ledger contains one pending record. Its stored input digest can be recomputed. The hypothetical entry is at the 12:05 open. |
| Reopen the database and replay from the stored inputs. Request settlement at 12:14. | Candidate replay agrees. Settlement is still pending because the bar opening at 12:10 closes at 12:15. The learning query has no settled sample. |
| Supply the required fixture bars at 12:15. Later submit revised data with a different exit price. | The record resolves once and retains the first exit price of 110. The revision creates no extra learning sample. |
| In separate runs, remove a required bar, change its source, or change the implementation fingerprint. | Each window is excluded. Its candidate returns contribute no ranking adjustment. |

The fixture covers restart behavior, timing and source consistency. A second fixture submits four simultaneous captures and checks that exactly one succeeds. A third exercises the paper worker and its replay API and checks that a replayed HOLD leaves the fill ledger empty. [Executable fixtures](../tests/test_decision_evidence.py)

### Data lineage and measurement

The display feed may switch exchanges when a public quote becomes unavailable. Its observation belongs to the named venue. Settlement reads the completed candle series recorded for the decision. A live price from another venue cannot supply a missing bar. This distinction lets the operator keep observing the market during an outage while preserving the meaning of a later strategy comparison. [Quote feed](../src/project_invest/services/market_quotes.py) · [Settlement implementation](../src/project_invest/services/decision_evidence.py)

For an evaluation beyond these fixtures, record capture attempts, admitted identities, eligible windows, exclusion reasons and replay agreements. Report replay agreement among compatible records, and disclose excluded and pending counts beside it. Separately measure capture-to-settlement delay from the last required bar close. No measured field reliability or trading advantage is asserted in this draft.

### Candidate combination

**Recovery when an observation service fails.** Suppose the first of two required five-minute bars is absent from the local copy, the second is present, and a refresh fails. The newest local timestamp alone suggests the observation window has elapsed. Treating that cache as a successful refresh could permanently exclude the decision before the missing bar arrives. The paper worker checks refresh status before calling settlement and leaves the window pending during that failure. After a successful refresh it evaluates the original window. Both required compatible bars produce a resolved result; a persistent gap in an otherwise eligible series produces an exclusion. The fixture exercises the failure and recovery through the paper worker and inspects the same database record before and after recovery. [Worker integration test](../tests/test_decision_evidence.py)

**Execution record.** An automatic paper fill records the candle source, instrument, interval, opening time and reference close alongside the simulated fill price and fee. The reference identifies what the worker used at decision time. Re-fetching a corrected cache later can produce a different close. Older receipts can lack source information. This execution record complements the frozen alternative-decision inputs and records a different event from the hypothetical horizon outcome. [Paper order model](../src/project_invest/domain/models.py) · [Automatic buy and sell fixture](../tests/test_crypto_compute.py)

The candidate technical subject is the coordination between transactional window admission, prospective time alignment, stored replay inputs and context-restricted consumption across asynchronous workers. Counsel could examine which combination, if any, distinguishes the implementation from earlier event processing, replay systems and off-policy evaluation. The named trading indicators, standard database transactions and SHA-256 are established building blocks. The current digests permit comparison against a trusted record. An actor able to replace both data and digest is outside that guarantee.

## Evidence and open work

The regression suite covers simultaneous capture, duplicate input, future bars, incomplete windows, version changes, modified payloads and replay of a HOLD without placing an order. Those tests can be reproduced with `python -m pytest -q tests/test_decision_evidence.py`. The implementation and assertions are available in [decision evidence](../src/project_invest/services/decision_evidence.py) and its [regression tests](../tests/test_decision_evidence.py).

Before selecting claims for filing, record each human contributor's specific contribution, date and supporting artifact. For each element of claim 1, identify the earliest supporting repository revision, its visibility on that date and the closest earlier disclosure. The project history records a period of public distribution before the repository became private. For the timing element in particular, distinguish the earlier single-pending-window constraint from the later admission-clock and settled-window checks. Counsel can then assess the supported scope and the disclosure chronology together. [Invention review and public history](INVENTION_REVIEW.md) · [Implementation contract](DECISION_EVIDENCE.md) · [WIPO Patent Drafting Manual](https://www.wipo.int/publications/en/details.jsp?id=4706)
