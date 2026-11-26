# Private invention disclosure for patent review

**Working title** · Capturing and settling alternative decisions against later observations in an asynchronous research system

**Draft dated 25 November 2026.** Project owner identified as Expediential. Filing status is unfiled. Human inventor names, individual contributions and conception dates await confirmation.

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

The candidate technical subject is the coordination between transactional window admission, prospective time alignment, stored replay inputs and context-restricted consumption across asynchronous workers. Counsel could examine which combination, if any, distinguishes the implementation from earlier event processing, replay systems and off-policy evaluation. The named trading indicators, standard database transactions and SHA-256 are established building blocks. The current digests permit comparison against a trusted record. An actor able to replace both data and digest is outside that guarantee.

## Evidence and open work

The regression suite covers simultaneous capture, duplicate input, future bars, incomplete windows, version changes, modified payloads and replay of a HOLD without placing an order. Those tests can be reproduced with `python -m pytest -q tests/test_decision_evidence.py`. The implementation and assertions are available in [decision evidence](../src/project_invest/services/decision_evidence.py) and its [regression tests](../tests/test_decision_evidence.py).

Before drafting filing claims, record each human contributor's specific contribution, date and supporting artifact. Map the proposed elements against prior art and earlier public revisions of this repository. Benchmark duplicate suppression, exclusion correctness and replay agreement under process interruptions and provider revisions. The earlier repository history, preliminary related work and outstanding questions are in the [invention review](INVENTION_REVIEW.md). The [implementation contract](DECISION_EVIDENCE.md) records the current numerical limits.
