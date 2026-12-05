# Private invention disclosure for patent review

**Working title** · Capturing and settling alternative decisions against later observations in an asynchronous research system

**Revised 5 December 2026.** Project owner identified as Expediential. Filing status is unfiled. Human inventor names, individual contributions and conception dates await confirmation.

## Abstract

A running research system records the decision it selected and the alternatives available at the same instant. A transaction admits one pending observation window for each instrument and interval. It fixes the input data, decision rules, source, cost assumptions and earliest eligible future observation. A later worker resolves that window from completed observations or records an exclusion. A replay operation checks the stored inputs and implementation before reconstructing the candidate decisions. A ranking operation uses settled records from a matching context while an independent execution path maintains the paper account.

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

Before drafting filing claims, record each human contributor's specific contribution, date and supporting artifact. Map the proposed elements against prior art and earlier public revisions of this repository. Benchmark duplicate suppression, exclusion correctness and replay agreement under process interruptions and provider revisions. The earlier repository history, preliminary related work and outstanding questions are in the [invention review](INVENTION_REVIEW.md). The [implementation contract](DECISION_EVIDENCE.md) records the current numerical limits.
