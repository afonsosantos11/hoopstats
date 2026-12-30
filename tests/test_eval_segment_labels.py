import importlib.util
from pathlib import Path

import pytest


def _load_module():
    path = Path(__file__).resolve().parents[1] / "scripts" / "eval_segment_labels.py"
    spec = importlib.util.spec_from_file_location("eval_segment_labels", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


eval_mod = _load_module()


def test_greedy_one_to_one_nearest_and_type_filter():
    labels = [
        {"type": "shot", "time_s": 100.0, "label": "true"},
        {"type": "shot", "time_s": 103.0, "label": "false"},
        {"type": "rebound", "time_s": 100.5, "label": "true"},
    ]
    events = [
        {"id": 1, "type": "shot", "start_s": 101.0, "status": "pending"},
        {"id": 2, "type": "rebound", "start_s": 100.5, "status": "pending"},
    ]
    stats = eval_mod.evaluate(labels, events, tolerance_s=2.0)
    # label 100.0 is nearer to shot at 101.0 than label 103.0 (also in tolerance).
    assert stats["tp"] == 2
    assert stats["fp"] == 0
    assert stats["fn"] == 0
    assert stats["false_unmatched"] == 1
    assert stats["unlabelled_events"] == []


def test_missing_event_is_false_negative_and_unlabelled_event_reported():
    labels = [
        {"type": "shot", "time_s": 10.0, "label": "true", "missed": True},
        {"type": "free_throw", "time_s": 20.0, "label": "false"},
    ]
    events = [
        {"id": 7, "type": "shot", "start_s": 40.0, "status": "pending"},
    ]
    stats = eval_mod.evaluate(labels, events, tolerance_s=2.0)
    assert (stats["tp"], stats["fp"], stats["fn"]) == (0, 0, 1)
    assert stats["false_unmatched"] == 1
    assert [e["id"] for e in stats["unlabelled_events"]] == [7]
    assert stats["precision"] == 0.0 and stats["precision_labelled"] is None


def test_uncertain_separate_and_tolerance_boundary():
    labels = [
        {"type": "shot", "time_s": 30.0, "label": "uncertain"},
        {"type": "shot", "time_s": 50.0, "label": "true"},
    ]
    events = [
        {"id": 1, "type": "shot", "start_s": 32.01, "status": "pending"},
        {"id": 2, "type": "shot", "start_s": 52.0, "status": "pending"},
    ]
    stats = eval_mod.evaluate(labels, events, tolerance_s=2.0)
    assert stats["uncertain_matched"] == 0
    assert stats["uncertain_unmatched"] == 1
    assert stats["tp"] == 1
    assert stats["fn"] == 0
    assert stats["fp"] == 0
    assert [e["id"] for e in stats["unlabelled_events"]] == [1]


def test_cli_paths_are_confined_to_repo():
    with pytest.raises(ValueError, match="inside the repository"):
        eval_mod.load_labels("../outside.json")
    with pytest.raises(ValueError, match="inside the repository"):
        eval_mod.fetch_events("/etc/passwd", 1)
    data, labels = eval_mod.load_labels("evals/game3/labels_0_600.json")
    assert data["game_id"] == 3 and labels
