"""Repair only a locally proven messages-403 backlog in this bound session."""
import json
from pathlib import Path
import re
import sqlite3

from recover_outbox import recover

SESSION = "a8c4635d-266c-430c-ba6a-c8f2f5c70aaa"
RECOVERY = "messages403-full5-20261221-1"


def main():
    root = Path.cwd().resolve()
    assert root.name == SESSION, "Unexpected session directory"
    database = root / "bridge.sqlite3"
    assert database.is_file(), "Session database missing"
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=5) as db:
        protocol = db.execute("SELECT value FROM meta WHERE key='protocol'").fetchone()
        assert protocol and json.loads(protocol[0]) == "cross-zone/v3"
        rows = db.execute("SELECT id,length(text),created FROM outbox WHERE sent=0 ORDER BY rowid").fetchall()
    candidates = [root.parent.parent / ".cac" / ("bridge-run-" + SESSION + ".log"),
                  root / "bridge.log", root / "logs" / "bridge.log"]
    observations = []
    blocked = False
    for path in candidates:
        if not path.is_file():
            continue
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 128 * 1024))
            lines = stream.read().decode("utf-8", errors="replace").splitlines()[-120:]
        posts = sum(bool(re.search(r"POST\s+route=messages\s+status=403\b", line)) for line in lines)
        retained = sum("Outbound messages retained for retry" in line and "403" in line for line in lines)
        auth_fail = sum(bool(re.search(r"route=auth.*status=(?:302|401|403)", line)) for line in lines[-20:])
        observations.append({"log": str(path), "messages_403_count": posts,
                             "retained_403_count": retained, "recent_auth_failures": auth_fail})
        blocked |= posts >= 2 and retained >= 1 and auth_fail == 0
    evidence = {"pending_count": len(rows), "pending_lengths": [r[1] for r in rows[:12]],
                "logs": observations, "inbound_exec_received": True, "tests_started": False}
    receipt = root / "outbox-recovery" / (RECOVERY + ".json")
    if receipt.exists():
        evidence["action"] = "EXISTING_RECEIPT_INSPECT_ONLY_NO_REPLAY"
    elif blocked and rows:
        evidence["action"] = "RECOVER_CONFIRMED_MESSAGES_403"
        evidence["recovery_result"] = recover(root, RECOVERY, SESSION)
    else:
        evidence["action"] = "NO_QUEUE_MUTATION_PRECONDITIONS_NOT_PROVEN"
    print(json.dumps(evidence, separators=(",", ":")))


if __name__ == "__main__":
    main()
