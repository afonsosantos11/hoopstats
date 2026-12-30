#!/usr/bin/env python3
"""Evaluate current auto DB events against a segment ground-truth label JSON file.

Paths must resolve inside the repository root.
"""

import argparse
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _repo_path(raw: str | Path) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        path = ROOT / path
    resolved = path.resolve()
    if not resolved.is_relative_to(ROOT):
        raise ValueError(f"path must stay inside the repository: {raw}")
    return resolved


def _is_true(item):
    return item.get("label", "true") == "true"


def load_labels(path):
    data = json.loads(_repo_path(path).read_text())
    labels = list(data.get("labels", []))
    for item in data.get("missed_true", []):
        item = dict(item)
        item.setdefault("label", "true")
        item["missed"] = True
        labels.append(item)
    for item in labels:
        item["type"] = str(item["type"])
        item["time_s"] = float(item["time_s"])
        item["label"] = str(item.get("label", "true")).lower()
        if item["label"] not in {"true", "false", "uncertain"}:
            raise ValueError(f"unknown label {item['label']!r}")
    return data, labels


def fetch_events(db_path, game_id, start_s=None, end_s=None):
    conn = sqlite3.connect(_repo_path(db_path))
    conn.row_factory = sqlite3.Row
    try:
        sql = "SELECT id, type, status, source, start_s, confidence FROM events WHERE game_id = ? AND source = 'auto'"
        params = [game_id]
        if start_s is not None:
            sql += " AND start_s >= ?"
            params.append(float(start_s))
        if end_s is not None:
            sql += " AND start_s <= ?"
            params.append(float(end_s))
        sql += " ORDER BY start_s, id"
        return [dict(row) for row in conn.execute(sql, params)]
    finally:
        conn.close()


def greedy_match(labels, events, tolerance_s=2.0):
    pairs = []
    for li, label in enumerate(labels):
        for ei, event in enumerate(events):
            if label["type"] != event["type"]:
                continue
            dt = abs(label["time_s"] - float(event["start_s"]))
            if dt <= tolerance_s:
                pairs.append((dt, li, ei))
    pairs.sort(key=lambda p: (p[0], p[1], p[2]))
    label_to_event = {}
    used_events = set()
    for _dt, li, ei in pairs:
        if li in label_to_event or ei in used_events:
            continue
        label_to_event[li] = ei
        used_events.add(ei)
    return label_to_event


def evaluate(labels, events, tolerance_s=2.0):
    label_to_event = greedy_match(labels, events, tolerance_s)
    stats = {
        "events": len(events),
        "labels": len(labels),
        "tp": 0,
        "fp": 0,
        "fn": 0,
        "uncertain_matched": 0,
        "uncertain_unmatched": 0,
        "false_unmatched": 0,
        "unlabelled_events": [],
        "matched": [],
        "missed_true": [],
    }
    for li, label in enumerate(labels):
        ei = label_to_event.get(li)
        event = events[ei] if ei is not None else None
        kind = label["label"]
        if kind == "true":
            if event is not None:
                stats["tp"] += 1
            else:
                stats["fn"] += 1
                stats["missed_true"].append(label)
        elif kind == "false":
            if event is not None:
                stats["fp"] += 1
            else:
                stats["false_unmatched"] += 1
        else:
            if event is not None:
                stats["uncertain_matched"] += 1
            else:
                stats["uncertain_unmatched"] += 1
        if event is not None:
            stats["matched"].append((label, event))
    matched_events = {ei for ei in label_to_event.values()}
    stats["unlabelled_events"] = [e for ei, e in enumerate(events) if ei not in matched_events]
    denom_labelled = stats["tp"] + stats["fp"]
    denom_r = stats["tp"] + stats["fn"]
    denom_conservative = denom_labelled + len(stats["unlabelled_events"])
    stats["precision_labelled"] = stats["tp"] / denom_labelled if denom_labelled else None
    stats["precision"] = stats["tp"] / denom_conservative if denom_conservative else None
    stats["recall"] = stats["tp"] / denom_r if denom_r else None
    return stats


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db_path")
    parser.add_argument("game_id", type=int)
    parser.add_argument("labels_json")
    parser.add_argument("start_s", nargs="?", type=float)
    parser.add_argument("end_s", nargs="?", type=float)
    parser.add_argument("--tol", type=float, default=2.0, help="time tolerance in seconds")
    args = parser.parse_args(argv)

    data, labels = load_labels(args.labels_json)
    start_s, end_s = args.start_s, args.end_s
    if start_s is None and end_s is None and data.get("segment"):
        seg = data["segment"]
        if isinstance(seg, list) and len(seg) >= 2:
            start_s, end_s = seg[0], seg[1]
    events = fetch_events(args.db_path, args.game_id, start_s, end_s)
    stats = evaluate(labels, events, args.tol)
    p = stats["precision"]
    r = stats["recall"]
    print(f"game={args.game_id} segment={start_s}..{end_s} tol={args.tol}s")
    print(
        f"events={stats['events']} labels={stats['labels']} "
        f"tp={stats['tp']} fp={stats['fp']} fn={stats['fn']} "
        f"uncertain={stats['uncertain_matched']}/{stats['uncertain_unmatched']} "
        f"(matched/unmatched) false_unmatched={stats['false_unmatched']}"
    )
    p_labelled = stats["precision_labelled"]
    denom_p = stats["tp"] + stats["fp"] + len(stats["unlabelled_events"])
    print(
        "precision="
        + (f"{p:.3f} ({stats['tp']}/{denom_p}, unlabelled counted as errors)" if p is not None else "n/a")
        + " labelled_precision="
        + (f"{p_labelled:.3f} ({stats['tp']}/{stats['tp'] + stats['fp']})" if p_labelled is not None else "n/a")
        + " recall="
        + (f"{r:.3f} ({stats['tp']}/{stats['tp'] + stats['fn']})" if r is not None else "n/a")
    )
    if stats["missed_true"]:
        print("false negatives:")
        for label in stats["missed_true"]:
            tag = " missed_true" if label.get("missed") else ""
            print(f"  {label['type']} {label['time_s']:.1f}{tag}")
    if stats["unlabelled_events"]:
        print("events not covered by labels:")
        for event in stats["unlabelled_events"]:
            print(f"  #{event['id']} {event['type']} {float(event['start_s']):.1f} ({event['status']})")
    print("matched:")
    for label, event in stats["matched"]:
        dt = float(event["start_s"]) - label["time_s"]
        print(
            f"  {label['label']:9} {label['type']:9} label={label['time_s']:.1f} "
            f"#{event['id']} {float(event['start_s']):.1f} dt={dt:+.2f}"
        )


if __name__ == "__main__":
    main()
