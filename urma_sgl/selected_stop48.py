"""在用例边界停止 hidden=5120 测试，并返回混跑组的均值。"""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import time

import selected_matrix as runner
from selected_continue import guard_checkpoint

TARGET = 48
TASK = "urma-hidden5120-scale160"
TERMINAL = {"PASS", "FAIL", "BLOCKED", "NEEDS_HUMAN", "CANCELLED", "TIMED_OUT"}


def load_checkpoint(stream):
    state = json.load(stream)
    if state["revision"] != runner.PIN or len(state["hosts"]) != 8:
        raise RuntimeError("checkpoint_binding")
    if [row["case"] for row in state["completed"]] != list(range(1, 1 + len(state["completed"]))):
        raise RuntimeError("checkpoint_case_order")
    return state


def task_status(db):
    row = db.execute("SELECT state FROM tasks WHERE task_id=? AND iteration=1", (TASK,)).fetchone()
    return row[0] if row else None


def recover_blocked_write(path, state):
    err = Path("runs") / TASK / "1" / "execution" / "stderr.log"
    if not err.is_file() or b"selected_runner=PermissionError" not in err.read_bytes()[-1024:]:
        return state, False
    partial = path.with_suffix(".partial")
    if not partial.is_file():
        return state, False
    with partial.open(encoding="utf-8") as stream:
        saved = load_checkpoint(stream)
    if saved["hosts"] != state["hosts"] or saved["completed"][:len(state["completed"])] != state["completed"]:
        raise RuntimeError("checkpoint_progress_mismatch")
    if saved.get("failure") and saved["pending"] == state["pending"]:
        runner.save(saved)
        return saved, True
    if saved["pending"] is not None:
        # 启动下一用例前必须先写入 checkpoint。被拦下的 pending 对应尚未启动的用例。
        if state["pending"] is None and saved["completed"] == state["completed"] and not saved.get("failure"):
            return state, True
        return state, False
    runner.save(saved)
    return saved, True


def monitor(db, path, deadline):
    while time.monotonic() < deadline - 240:
        original = task_status(db)
        if path.is_file():
            try:
                with path.open(encoding="utf-8") as stream:
                    state = load_checkpoint(stream)
            except PermissionError:
                continue
            pending = state["pending"] or {}
            if original in TERMINAL:
                return state, original, False
            if len(state["completed"]) >= TARGET - 1 and (
                    len(state["completed"]) >= TARGET or pending.get("case", 0) >= TARGET):
                try:
                    checkpoint = guard_checkpoint(path)
                except OSError as exc:
                    if getattr(exc, "winerror", None) in (2, 32):
                        continue
                    raise
                # 用例提交 pending 后才启动。此处暂缓替换，当前用例仍能跑到所有节点退出。
                with checkpoint:
                    state = load_checkpoint(checkpoint)
                    until = min(deadline - 230, time.monotonic() + 270)
                    while original not in TERMINAL and time.monotonic() < until:
                        original = task_status(db)
                        if original not in TERMINAL:
                            time.sleep(0.15)
                if original in TERMINAL:
                    state, limited = recover_blocked_write(path, state)
                    return state, original, limited
        elif original in TERMINAL:
            return {"completed": [], "pending": None}, original, False
        time.sleep(0.15)
    raise RuntimeError("monitor_deadline")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    deadline = time.monotonic() + args["budget_seconds"]
    path = runner.STAGE / "checkpoint.json"
    database = Path("bridge.sqlite3").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(database, uri=True, timeout=5)) as db:
        state, original, limited = monitor(db, path, deadline)
    if limited and len(state["completed"]) < TARGET and not state.get("failure") and state["pending"] is None:
        runner.MATRIX = runner.MATRIX[:TARGET]
        runner.run_matrix(state["hosts"], runner.password(), state, deadline, check_before_case=False)

    completed = len(state["completed"])
    rows = state["completed"][:TARGET]
    report = {"revision": runner.PIN, "scenario": "clos_fullmesh", "target": TARGET,
              "completed": completed, "stopped_at_boundary": limited, "original_task_state": original,
              "pending": state["pending"], "failure": state.get("failure"),
              "total_mean_gb_s_per_rank_by_case": [
                  round(row["bandwidth_gb_s_per_rank"]["total"]["mean"], 6) for row in rows
              ]}
    ok = completed >= TARGET and not state["pending"]
    print(json.dumps(report, ensure_ascii=True, allow_nan=False, separators=(",", ":")),
          file=sys.stdout if ok else sys.stderr)
    return int(not ok)


if __name__ == "__main__":
    raise SystemExit(main())
