from __future__ import annotations

import json
from datetime import datetime, timezone

from project_invest.services.sentiment import LocalSentimentProvider


def test_local_sentiment_provider_uses_fallback_root(tmp_path) -> None:
    configured_root = tmp_path / "runtime" / "sentiment"
    fallback_root = tmp_path / "runtime" / "data_lake" / "sentiment"
    fallback_root.mkdir(parents=True)
    (fallback_root / "default.json").write_text(
        json.dumps({"score": 0.25, "intensity": 0.4}),
        encoding="utf-8",
    )

    provider = LocalSentimentProvider(configured_root)
    provider.fallback_root = fallback_root

    snapshot = provider.get_snapshot("RELIANCE.NS")

    assert snapshot.score == 0.25
    assert snapshot.intensity == 0.4


def test_local_sentiment_provider_excludes_future_or_unavailable_observations(tmp_path) -> None:
    root = tmp_path / "sentiment"
    root.mkdir()
    decision_time = datetime(2025, 1, 5, tzinfo=timezone.utc)
    payload = {
        "observations": [
            {"published_at": "2025-01-02T09:00:00Z", "observed_at": "2025-01-02T09:05:00Z", "score": 0.2, "intensity": 0.4},
            {"published_at": "2025-01-04T09:00:00Z", "observed_at": "2025-01-06T09:05:00Z", "score": -0.9, "intensity": 1.0},
        ]
    }
    (root / "RELIANCE.NS.json").write_text(json.dumps(payload), encoding="utf-8")

    snapshot = LocalSentimentProvider(root).get_snapshot("RELIANCE.NS", as_of=decision_time)

    assert snapshot.score == 0.2
    assert snapshot.intensity == 0.4


def test_undated_headline_is_display_only(tmp_path):
    (tmp_path / "ABC.json").write_text(json.dumps({"headlines": ["strong profit growth"]}))
    feed = LocalSentimentProvider(tmp_path)
    assert feed.get_snapshot("ABC").score > 0
    assert feed.get_snapshot("ABC", datetime(2020, 1, 1, tzinfo=timezone.utc)).intensity == 0


def test_future_publication_cannot_influence_a_past_decision(tmp_path):
    rows = [{"published_at": "2025-03-02T00:00:00Z", "observed_at": "2025-01-02T00:00:00Z", "score": 1, "intensity": 1}]
    assert LocalSentimentProvider(tmp_path)._snapshot_as_of(rows, datetime(2025, 2, 1, tzinfo=timezone.utc)).intensity == 0


def test_revision_uses_observation_time_to_break_publication_ties(tmp_path):
    first = {"published_at": "2025-01-01T00:00:00Z", "observed_at": "2025-01-01T00:00:00Z", "score": .1, "intensity": 1}
    later = {**first, "score": .8, "observed_at": "2025-01-03T00:00:00Z"}
    assert LocalSentimentProvider(tmp_path)._snapshot_as_of([first, later], datetime(2025, 1, 4, tzinfo=timezone.utc)).score == .8


def test_nan_sentiment_cannot_become_a_directional_signal(tmp_path):
    row = {"published_at": "2025-01-01T00:00:00Z", "observed_at": "2025-01-01T00:00:00Z", "score": "NaN", "intensity": 1}
    assert LocalSentimentProvider(tmp_path)._snapshot_as_of([row], datetime.now(timezone.utc)).intensity == 0


def test_current_view_uses_latest_available_observation(tmp_path):
    row = {"published_at": "2020-01-01T00:00:00Z", "observed_at": "2020-01-02T00:00:00Z", "score": -.5, "intensity": .8}
    (tmp_path / "ABC.json").write_text(json.dumps({"observations": [row]}))
    assert LocalSentimentProvider(tmp_path).get_snapshot("ABC").score == -.5


def test_headline_words_do_not_match_unrelated_substrings(tmp_path):
    provider = LocalSentimentProvider(tmp_path)
    assert provider._score_headlines(["Heartbeat mission recording"]) == 0.0
    assert provider._score_headlines(["Strong profit!"]) == 1.0


def test_headline_intensity_counts_real_text_entries(tmp_path):
    path = tmp_path / "TEST.json"
    provider = LocalSentimentProvider(tmp_path)
    path.write_text(json.dumps({"headlines": "profit"}))
    assert provider.get_snapshot("TEST").intensity == 0
    path.write_text(json.dumps({"headlines": [None, " ", "profit"]}))
    snapshot = provider.get_snapshot("TEST")
    assert snapshot.score == 1 and snapshot.intensity == .05


def test_legacy_scores_are_finite_and_bounded(tmp_path):
    path = tmp_path / "TEST.json"
    provider = LocalSentimentProvider(tmp_path)
    for value in ("garbled", "nan", None):
        path.write_text(json.dumps({"score": value, "intensity": .7}))
        assert provider.get_snapshot("TEST").intensity == 0
    path.write_text(json.dumps({"score": -12, "intensity": 2}))
    snapshot = provider.get_snapshot("TEST")
    assert (snapshot.score, snapshot.intensity) == (-1, 1)
