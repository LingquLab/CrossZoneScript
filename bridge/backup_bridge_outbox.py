#!/usr/bin/env python3
"""完整备份一个 Bridge 会话的待发送消息，然后从发送队列移除。"""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
import uuid


def drain(state, lock):
    db = state / "bridge.sqlite3"
    if not db.is_file():
        raise FileNotFoundError(db)
    with lock(state), closing(sqlite3.connect(db.as_uri() + "?mode=rw", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        rows = [dict(row) for row in conn.execute(
            "SELECT rowid, id, text, sent, created FROM outbox WHERE sent = 0 ORDER BY rowid"
        )]
        if not rows:
            conn.rollback()
            return {"removed": 0, "pending": 0, "backup": None}

        now = datetime.now(timezone.utc)
        backup = state / ("outbox-unsent-" + now.strftime("%Y%m%dT%H%M%S%fZ") + ".json")
        contents = {"session_id": state.name, "created_utc": now.isoformat(), "outbox": rows}
        fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(contents, file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        if json.loads(backup.read_text(encoding="utf-8")) != contents:
            raise RuntimeError("Backup verification failed")

        removed = conn.execute("DELETE FROM outbox WHERE sent = 0").rowcount
        pending = conn.execute("SELECT COUNT(*) FROM outbox WHERE sent = 0").fetchone()[0]
        if removed != len(rows) or pending:
            raise RuntimeError("Outbox verification failed")
        conn.commit()
        return {"removed": removed, "pending": pending, "backup": str(backup)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=uuid.UUID)
    parser.add_argument("--config", type=Path, default=Path("config.local.json"))
    parser.add_argument("--bridge-dir", type=Path, default=Path.cwd())
    args = parser.parse_args()
    bridge = args.bridge_dir.resolve()
    if not (bridge / "cross_zone" / "cli.py").is_file():
        parser.error("Go to the Bridge directory or pass --bridge-dir.")
    sys.path.insert(0, str(bridge))
    from cross_zone.cli import InstanceLock

    config = args.config.resolve()
    if not config.is_file():
        parser.error("Pass the original Bridge config path with --config.")
    state = config.parent / ".state" / str(args.session)
    try:
        report = drain(state, InstanceLock)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(report, ensure_ascii=True))


if __name__ == "__main__":
    main()
