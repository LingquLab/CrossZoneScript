"""Run or inspect the EP16 reuse comparison through the saved green launcher."""
import json
import logging
import os
from pathlib import Path
import re
import shlex

import paramiko

from deploy import connect, run
from dpapi import dpapi_transform
from launch_legacy import ROUTES_SHA256, remote_argv
from resume_deploy import FIRST, SECOND
from retest_ep16 import BINARY, VERIFY

ROOT = "/var/tmp/tilexr-ep16-1fe52041/sleepat-c1332cc-ade137040c"
REVISION = "c1332cc11c72aa7e359dbcc6832e7c7a5025a5cf"
BINARY_SHA256 = "4734a78857bd34d3d5340e5dbc0548dd67cc05bf6c1ec73475dd4a2cdae97eee"
OUTPUT = "ep16-reuse-compare-7caf8924"


def main():
    import sys
    options = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")) if sys.argv[1:2] == ["--args-file"] else {}
    action = options.get("action","run")
    if action not in ("run", "tune", "status", "tune-status", "baseline"):
        raise ValueError("unknown benchmark action")
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    store = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
    credentials = json.loads(dpapi_transform(store.read_bytes(), encrypt=False))
    for entry in (FIRST, SECOND):
        try:
            client = connect(entry, credentials[entry])
            break
        except (OSError, paramiko.SSHException):
            continue
    else:
        print(json.dumps({"stage":"connect","status":"unavailable"}))
        return 1

    with client:
        if action in ("run", "tune"):
            verify = shlex.join(["bash","-c",VERIFY,"--",ROOT,REVISION,BINARY_SHA256,BINARY,ROUTES_SHA256,"routes.u8"])
            for index, host in enumerate((FIRST,SECOND)):
                status, _ = run(client, remote_argv(entry,host,verify), 45)
                if status:
                    print(json.dumps({"stage":"verify_saved_build","host_index":index,"exit":status}))
                    return 1
        source = Path(__file__).with_name("reuse_compare_runner.py").read_text(encoding="utf-8-sig")
        init = 'source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1 && exec "$@"'
        budget = 3500 if action in ("run", "tune") else 32
        directory = OUTPUT + "-tune" if action in ("tune", "tune-status") else OUTPUT
        remote_action = "status" if action == "tune-status" else action
        argv = ["bash","-c",init,"--","timeout","-k","20s",str(budget),"python3","-c",source,
                ROOT,directory,remote_action,REVISION]
        status, output = run(client, remote_argv(entry,FIRST,shlex.join(argv)), budget+35)
    records = [line for line in output.splitlines() if line.startswith("{")]
    for line in records:
        print(json.dumps(json.loads(line), ensure_ascii=True))
    if not records:
        errors = [line.strip() for line in output.splitlines()
                  if re.match(r"^(?:ValueError|RuntimeError|AssertionError|FileNotFoundError|ImportError|ModuleNotFoundError):",line)]
        print(json.dumps({"stage":action,"exit":status,"error":errors[-1][:400] if errors else "no structured result"}))
        return 1
    return int(bool(status))


if __name__ == "__main__":
    raise SystemExit(main())
