"""Repeat the retained ma-0 CCU correctness fixture without replacing artifacts."""
import argparse
import base64
import json
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", required=True)
    options = parser.parse_args()
    args = json.loads(Path(options.args_file).read_text(encoding="utf-8"))
    assert args in ({"attempt": 2}, {"attempt": 3}, {"attempt": 4}), "uninspected attempt"
    attempt = args["attempt"]
    remote = Path(__file__).with_name("retest_ma0_send_remote.py").read_text(encoding="utf-8")
    payload = base64.b64encode(json.dumps(args).encode()).decode("ascii")
    command = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "ma-0",
               "python3", "-", payload]
    try:
        result = subprocess.run(command, input=remote, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=1900)
    except subprocess.TimeoutExpired:
        sys.stderr.write("ma-0 SSH deadline reached; inspect remote effects before retry\n")
        return 1
    Path("ma0-ccu-retest-r%d.stdout.log" % attempt).write_text(result.stdout, encoding="utf-8")
    Path("ma0-ccu-retest-r%d.stderr.log" % attempt).write_text(result.stderr, encoding="utf-8")
    try:
        evidence = json.loads(result.stdout)
    except (ValueError, TypeError):
        sys.stderr.write(json.dumps({"host": "ma-0", "sshExitCode": result.returncode,
                                    "error": "invalid remote evidence; inspect saved logs"}) + "\n")
        return 1
    print(json.dumps(evidence))
    if result.returncode or evidence.get("status") != "passed":
        fields = ("host", "status", "deviceTestsRun", "errorClass", "detail", "savedResult")
        brief = {key: evidence[key] for key in fields if key in evidence}
        brief["runs"] = [{k: run[k] for k in
                          ("case", "runnerExitCode", "deviceTestsRun", "cleanupConfirmed",
                           "exitCodes", "errorClass", "detail") if k in run}
                         for run in evidence.get("runs", [])]
        sys.stderr.write(json.dumps(brief) + "\n")
        return 1
    assert len(evidence["runs"]) == 2
    assert all(run["cleanupConfirmed"] and run["remoteTxBytesVerified"]
               for run in evidence["runs"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
