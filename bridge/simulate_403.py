"""Run the published fix's synthetic 403 regressions in a disposable checkout."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

REVISION = "de54e94761bb56052dd5e95e4d33341073236d51"
REPOSITORY = "https://github.com/LingquLab/harness.git"
stage = "prepare"


def main():
    global stage
    root = Path.cwd()
    log_path = root / "simulation-403.log"
    # Only synthetic fixtures run. Never load a live config or live state DB.
    with log_path.open("wb") as log, tempfile.TemporaryDirectory(prefix="simulation-403-", dir=root) as tmp:
        checkout = Path(tmp)
        for stage_name, command, timeout in (
            ("git_init", ["git", "init", "--quiet"], 10),
            ("git_origin", ["git", "remote", "add", "origin", REPOSITORY], 10),
            ("git_fetch", ["git", "fetch", "--quiet", "--depth=1", "origin", REVISION], 90),
            ("git_checkout", ["git", "checkout", "--quiet", "--detach", REVISION], 15),
        ):
            stage = stage_name
            subprocess.run(command, cwd=checkout, stdout=log, stderr=log, timeout=timeout, check=True)
        stage = "verify_revision"
        actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, timeout=10, text=True).strip()
        if actual != REVISION:
            raise ValueError("revision_mismatch")
        stage = "simulate_403"
        plugin = checkout / "plugins" / "cross-zone-development"
        runner = (
            "import sys,unittest;sys.path[:0]=['.','tests'];"
            "suite=unittest.defaultTestLoader.discover('tests',pattern='test_delivery.py');"
            "result=unittest.TextTestRunner(verbosity=2).run(suite);"
            "sys.exit(0 if result.wasSuccessful() and result.testsRun==15 else 1)"
        )
        completed = subprocess.run([sys.executable, "-c", runner], cwd=plugin,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90)
        log.write(completed.stdout)
        log.flush()
        output = completed.stdout.decode("utf-8", errors="replace")
        if completed.returncode != 0 or not re.search(r"Ran 15 tests\b", output):
            raise RuntimeError("simulation_failed")
    print(json.dumps({
        "simulation": "PASS", "revision": actual, "tests_passed": 15,
        "scenarios": ["403_head_isolated_later_result_delivered", "persistent_403_budget_and_backoff",
                      "reconnect_sends_failure_and_recovery", "restart_preserves_ids_and_budget",
                      "backup_failure_and_corruption_rollback", "crash_after_hub_acceptance_deduplicates",
                      "task_executes_once", "auth_403_not_misclassified", "delivery_mode_preserved",
                      "final_notice_retry", "concurrent_results_preserved", "secret_filter_and_session_isolation"],
        "live_bridge_modified": False, "real_hub_403_triggered": False,
        "synthetic_transport_only": True, "isolated_checkout_removed": True,
        "full_log_retained_locally": True
    }, separators=(",", ":")))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Raw Git/test output and paths stay local; failures cannot become PASS.
        print(json.dumps({"simulation": "FAIL", "stage": stage, "error_class": type(error).__name__,
                          "live_bridge_modified": False, "full_log_retained_locally": True}))
        sys.exit(1)
