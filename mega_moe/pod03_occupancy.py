#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""读取 Pod 0–3 上各自 0–3 号卡的进程占用。"""
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sys

from pod_common import connect
from pod_pair36_read import ROOT, scan_devices


def main():
    logging.disable(logging.CRITICAL)
    ROOT.mkdir(parents=True, exist_ok=True)
    old = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(old / "urma-bench" / "ssh-deps"))
    for index in range(4):
        report = {"host_index": index}
        client = None
        try:
            client = connect(index)
            rows = scan_devices(client, range(4), stop_at_idle=False)
            assert [row['device'] for row in rows] == list(range(4))
            report['cards'] = rows
        except Exception as exc:
            report['error_type'] = type(exc).__name__
        finally:
            if client is not None:
                client.close()
        report['checked_at_utc'] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        print(json.dumps(report))


if __name__ == '__main__':
    main()
