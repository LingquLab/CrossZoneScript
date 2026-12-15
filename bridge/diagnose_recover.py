"""Confirm this session's outbound 403, then perform verified outbox recovery."""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import sqlite3

parser = argparse.ArgumentParser()
parser.add_argument("--args-file", required=True, type=Path)
args = json.loads(parser.parse_args().args_file.read_text())
root = Path.cwd().resolve()
assert root.name == args["session"]
database = root / "bridge.sqlite3"
assert database.is_file()
connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=5)
previous = connection.execute("SELECT state FROM tasks WHERE task_id=? AND iteration=?",
                              ("bridge-outbox-recovery", 1)).fetchone()
pending = connection.execute(
    "SELECT rowid,id,length(text) FROM outbox WHERE sent=0 ORDER BY rowid").fetchall()
connection.close()
# Inspect bounded log tails only. Never export log text or pending bodies.
candidates = []
for parent in [root, root.parent, root.parent.parent]:
    for pattern in ["*.log", "logs/*.log", "logs/*/*.log", ".cac/bridge-run-" + args["session"] + ".log"]:
        for path in parent.glob(pattern):
            if path.is_file() and path not in candidates:
                candidates.append(path)
candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
matches = []
for path in candidates[:30]:
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - 131072))
        text = stream.read().decode("utf-8", errors="replace")
    count = sum(bool(re.search(
        r"(route=messages.{0,100}(?:status=403|HTTP 403)|"
        r"Outbound messages retained.{0,100}HTTP 403|"
        r"HAPI HTTP 403)", line, re.I)) for line in text.splitlines())
    if count:
        matches.append(dict(file=str(path),outbound_403_count=count))
evidence = dict(session=args["session"],pending=len(pending),
                pending_sizes=[row[2] for row in pending[:8]],
                inbound_execution=True,logs_with_403=matches)
receipt = root / "outbox-recovery" / (args["recovery_id"] + ".json")
if receipt.is_file():
    prior = json.loads(receipt.read_text())
    print(json.dumps(dict(recovery="PREVIOUS_RECEIPT_FOUND_NO_REPLAY",
                          original=prior,diagnosis=evidence,tests_started=False)))
elif previous and previous[0] in ("RUNNING", "QUEUED"):
    print(json.dumps(dict(recovery="PREVIOUS_REQUEST_STILL_ACTIVE",
                          previous_state=previous[0],diagnosis=evidence,tests_started=False)))
elif pending and matches:
    spec = importlib.util.spec_from_file_location(
        "outbox_recovery", Path(__file__).with_name("recover_outbox.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report = module.recover(root,args["recovery_id"],args["session"])
    report["diagnosis"] = evidence
    print(json.dumps(report))
else:
    print(json.dumps(dict(recovery="NOT_APPLIED",diagnosis=evidence,
                          reason="no pending messages" if not pending else
                          "outbound 403 log not found in bounded search",
                          tests_started=False)))
