"""One authorized synthetic large-message probe, using a real Hub transport."""
import json
import logging
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

REVISION = "d05f96f325309417f33c46cf5d9baec7d240c8a7"
SESSION = "6e2de21a-60eb-43eb-8aff-b9cc2a1e62ad"
TASK = "bridge-403-final-verification"
stage = "preflight"


def probe(config, directory, session):
    from cross_zone.controller import Bridge
    from cross_zone.hapi import HapiClient, HapiError
    from cross_zone.protocol import wire

    class RecordedClient(HapiClient):
        def __init__(self):
            super().__init__(config["hub_url"], config["access_key"], timeout=15,
                             delivery_mode=config.get("delivery_mode", "queue"))
            self.observations = []

        def send(self, target, text, event_id):
            try:
                response = super().send(target, text, event_id)
            except HapiError as error:
                self.observations.append({"id": event_id, "accepted": False,
                                          "http_status": error.status,
                                          "route": error.route, "method": error.method})
                raise
            self.observations.append({"id": event_id, "accepted": True})
            return response

    client = RecordedClient()
    # Authenticate normally and confirm this exact session, without changing permissions.
    client.messages(session, limit=1)
    probe_id = "green-real403-" + uuid.uuid4().hex
    body = wire({"protocol": "cross-zone/v3", "type": "DELIVERY_PROBE", "event_id": probe_id,
                 "task_id": TASK, "iteration": 1,
                 "summary": "Authorized synthetic 403 reproduction probe; not a task RESULT.",
                 "padding": " " * (256 * 1024)}, readable=True)
    cfg = dict(config, session_id=session, state_dir=str(directory / "isolated-state"),
               workspace_dir=str(directory), max_concurrent_tasks=1)
    bridge = Bridge(cfg, client)
    try:
        with bridge.store.db:
            bridge.store.db.execute("INSERT INTO outbox(id,text,created) VALUES (?,?,?)", (probe_id, body, 0))
        try:
            bridge.flush()  # One large send. Production recovery, no injected exception.
        except HapiError as error:
            return {"real_probe": "NOT_REPRODUCED", "real_hub_403_triggered": False,
                    "http_status": error.status, "route": error.route, "method": error.method,
                    "large_payload_utf8_bytes": len(body.encode()), "attempts": 1}, False
        rejected = next((row for row in client.observations if row["id"] == probe_id), None)
        if not rejected or rejected.get("http_status") != 403:
            return {"real_probe": "NOT_REPRODUCED", "real_hub_403_triggered": False,
                    "large_message_accepted": bool(rejected and rejected["accepted"]),
                    "large_payload_utf8_bytes": len(body.encode()), "attempts": 1}, False
        held = bridge.store.db.execute("SELECT * FROM delivery_holds WHERE id=?", (probe_id,)).fetchone()
        original = bridge.store.db.execute("SELECT * FROM outbox WHERE id=?", (probe_id,)).fetchone()
        notices = bridge.store.db.execute("SELECT * FROM delivery_notices ORDER BY rowid").fetchall()
        states = [{"status": row["phase"], "hub_accepted": bool(row["sent"]),
                   "event_id": row["id"]} for row in notices]
        recovered = any(row["phase"] == "CHANNEL_RECOVERED" and row["sent"] for row in notices)
        followup_sent = False
        followup_id = "green-real403-followup-" + uuid.uuid4().hex
        if recovered:
            followup = wire({"protocol": "cross-zone/v3", "type": "DELIVERY_PROBE",
                             "event_id": followup_id, "task_id": TASK, "iteration": 1,
                             "summary": "Real 403 probe follow-up: short message delivered after automatic isolation. Synthetic transport check only."}, readable=True)
            with bridge.store.db:
                bridge.store.db.execute("INSERT INTO outbox(id,text,created) VALUES (?,?,?)", (followup_id, followup, 1))
            bridge.flush()
            followup_sent = bool(bridge.store.db.execute("SELECT sent FROM outbox WHERE id=?", (followup_id,)).fetchone()[0])
        preserved = bool(held and original and held["text"] == original["text"] == body and original["sent"] == 0)
        passed = preserved and recovered and followup_sent
        return {"real_probe": "PASS" if passed else "RECOVERY_UNCONFIRMED",
                "real_hub_403_triggered": True, "route": rejected["route"], "method": rejected["method"],
                "large_payload_utf8_bytes": len(body.encode()), "large_message_attempts": 1,
                "original_preserved_unsent": preserved, "notifications": states,
                "followup_hub_accepted": followup_sent, "followup_event_id": followup_id if followup_sent else None,
                "original_message_id": probe_id, "tasks_executed": 0}, passed
    finally:
        bridge.close()


def verify_regressions(plugin, log):
    runner = (
        "import sys,unittest;sys.path[:0]=['.','tests'];"
        "loader=unittest.defaultTestLoader;"
        "suite=unittest.TestSuite([loader.discover('tests',pattern='test_delivery.py'),"
        "loader.discover('tests',pattern='test_manual_recovery.py')]);"
        "result=unittest.TextTestRunner(verbosity=2).run(suite);"
        "sys.exit(0 if result.wasSuccessful() and result.testsRun==26 else 1)"
    )
    completed = subprocess.run([sys.executable, "-c", runner], cwd=plugin,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90)
    log.write(completed.stdout.decode("utf-8", errors="replace"))
    log.flush()
    if completed.returncode != 0:
        raise RuntimeError("recovery_regressions_failed")


def main():
    global stage
    root = Path.cwd().resolve()
    if root.name != SESSION or root.parent.name != ".state":
        raise ValueError("unexpected_session_directory")
    # The standard config is adjacent to .state; do not search for other credentials.
    config_path = root.parent.parent / "config.local.json"
    if not config_path.is_file():
        raise ValueError("standard_local_config_unavailable")
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if not isinstance(config.get("access_key"), str) or not config["access_key"]:
        raise ValueError("local_access_key_unavailable")
    directory = root / "real403-final-d05f96f"
    directory.mkdir()  # Exclusive one-shot fence, even when execution outcome is unknown.
    (directory / "started.json").write_text(json.dumps({"revision": REVISION, "session": SESSION}), encoding="utf-8")
    with (directory / "probe.log").open("w", encoding="utf-8") as log:
        logging.basicConfig(stream=log, level=logging.INFO, force=True)
        with tempfile.TemporaryDirectory(prefix="candidate-", dir=directory) as tmp:
            for stage_name, command, timeout in (
                ("git_init", ["git", "init", "--quiet"], 10),
                ("git_fetch", ["git", "fetch", "--quiet", "--depth=1", "https://github.com/LingquLab/harness.git", REVISION], 90),
                ("git_checkout", ["git", "checkout", "--quiet", "--detach", REVISION], 15),
            ):
                stage = stage_name
                subprocess.run(command, cwd=tmp, stdout=log, stderr=log, timeout=timeout, check=True)
            actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp, timeout=10, text=True).strip()
            if actual != REVISION:
                raise ValueError("revision_mismatch")
            plugin = Path(tmp) / "plugins" / "cross-zone-development"
            stage = "verify_both_recovery_paths"
            verify_regressions(plugin, log)
            sys.path.insert(0, str(plugin))
            stage = "real_hub_probe"
            result, passed = probe(config, directory, SESSION)
            result.update(revision=actual, regression_tests_passed=26, live_bridge_modified=False, live_outbox_modified=False,
                          isolated_state_retained=True, ai_review=False)
    (directory / "result.json").write_text(json.dumps(result), encoding="utf-8")
    print(json.dumps(result, separators=(",", ":")))
    return 0 if passed else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({"real_probe": "FAIL", "stage": stage, "error_class": type(error).__name__,
                          "http_status": getattr(error, "status", None),
                          "live_bridge_modified": False, "live_outbox_modified": False}))
        sys.exit(1)
