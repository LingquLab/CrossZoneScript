"""Repair only a locally proven messages-403 backlog in this bound session."""
import json
import os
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
    previous = root / "runs/bridge-messages403-recovery/1/execution"
    previous_record = previous / "execution.json"
    prior = json.loads(previous_record.read_text()) if previous_record.is_file() else None
    previous_action = None
    previous_stdout = previous / "stdout.log"
    if previous_stdout.is_file():
        for line in previous_stdout.read_text(errors="replace").splitlines()[-5:]:
            try:
                previous_action = json.loads(line).get("action", previous_action)
            except (ValueError, AttributeError):
                pass
    log_dirs = [root.parent.parent / ".cac"]
    if os.environ.get("BRIDGE_LOG_DIR"):
        configured = Path(os.environ["BRIDGE_LOG_DIR"])
        log_dirs.append(configured if configured.is_absolute() else root.parent.parent / configured)
    candidates = [folder / ("bridge-" + mode + "-" + SESSION + ".log")
                  for folder in log_dirs for mode in ["open", "run"]]
    candidates += [root / "bridge.log", root / "logs" / "bridge.log"]
    candidates = list(dict.fromkeys(candidates))
    observations = []
    blocked = False
    for path in candidates:
        if not path.is_file():
            continue
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 128 * 1024))
            lines = stream.read().decode("utf-8", errors="replace").splitlines()[-120:]
        posts = sum("route=messages" in line and bool(re.search(r"status=403\b", line)) for line in lines)
        retained = sum("Outbound messages retained for retry" in line and "403" in line for line in lines)
        auth_fail = sum(bool(re.search(r"route=auth.*status=(?:302|401|403)", line)) for line in lines[-20:])
        observations.append({"log": str(path), "messages_403_count": posts,
                             "retained_403_count": retained, "recent_auth_failures": auth_fail})
        blocked |= posts >= 1 and retained >= 1 and auth_fail == 0
    evidence = {"pending_count": len(rows), "pending_lengths": [r[1] for r in rows[:12]],
                "logs": observations, "inbound_exec_received": True, "tests_started": False,
                "previous_execution": {k: prior.get(k) for k in ["status", "exit_code"]} if prior else None,
                "previous_action": previous_action}
    receipt = root / "outbox-recovery" / (RECOVERY + ".json")
    incomplete_backups = list((root / "outbox-recovery").glob(RECOVERY + "-pending-*.json"))
    if receipt.exists():
        evidence["action"] = "EXISTING_RECEIPT_INSPECT_ONLY_NO_REPLAY"
    elif incomplete_backups:
        evidence["action"] = "EXISTING_BACKUP_INSPECT_ONLY_NO_REPLAY"
    elif prior and prior.get("status") not in ["EXITED", "NOT_STARTED", "START_FAILED"]:
        evidence["action"] = "PRIOR_EXECUTION_NOT_TERMINAL_NO_MUTATION"
    elif prior and previous_action != "NO_QUEUE_MUTATION_PRECONDITIONS_NOT_PROVEN":
        evidence["action"] = "PRIOR_EFFECTS_REQUIRE_INSPECTION_NO_MUTATION"
    elif blocked and rows:
        evidence["action"] = "RECOVER_CONFIRMED_MESSAGES_403"
        evidence["recovery_result"] = recover(root, RECOVERY, SESSION)
    else:
        evidence["action"] = "NO_QUEUE_MUTATION_PRECONDITIONS_NOT_PROVEN"
    print(json.dumps(evidence, separators=(",", ":")))


if __name__ == "__main__":
    main()
