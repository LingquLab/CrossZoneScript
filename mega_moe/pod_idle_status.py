#!/usr/bin/env python3
"""只读检查 Pod 4–7 的设备占用与近期验证阶段。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sys

from pod_common import connect
from pod_read_one_wqe import ROOT, occupancy


def probe(index):
    try:
        with connect(index) as client:
            cards = []
            for start in (0, 4):
                cards.extend(occupancy(client, range(start, start + 4)))
        return {"pod": index, "cards": {str(card["device"]): card["state"] for card in cards},
                "idle_cards": [card["device"] for card in cards if card["state"] == "idle"]}
    except Exception as exc:
        return {"pod": index, "state": "unknown", "error_type": type(exc).__name__}


def saved(path, keys):
    if not path.is_file() or path.stat().st_size > 65536:
        return None
    try:
        row = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {key: row[key] for key in keys if key in row}


def main():
    logging.disable(logging.CRITICAL)
    ROOT.mkdir(parents=True, exist_ok=True)
    previous = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(previous / "urma-bench" / "ssh-deps"))
    started = datetime.now(timezone.utc).isoformat()
    with ThreadPoolExecutor(max_workers=4) as pool:
        pods = list(pool.map(probe, (4, 5, 6, 7)))
    print(json.dumps({
        "started_utc": started, "finished_utc": datetime.now(timezone.utc).isoformat(),
        "pods": pods, "pods_with_idle_cards": [row["pod"] for row in pods if row.get("idle_cards")],
        "read_result": saved(ROOT / "read-result.json", ("status", "host_indices", "devices", "data_and_guard")),
        "last_read_stage": saved(ROOT / "read-failure.json", ("stage", "status_codes")),
        "pc16_pair_preflight": saved(Path("runs/pc16-read-pair-preflight/1/execution/stdout.log"),
                                     ("stage", "hosts", "status", "error_type", "detail")),
    }))


if __name__ == "__main__":
    main()
