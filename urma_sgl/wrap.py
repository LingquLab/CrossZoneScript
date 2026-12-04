"""Verify the documented FullMesh SQ ring wrap on the already-built candidate."""

import argparse
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path
import re
import sys

from deploy import REMOTE, password
from validate import run


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    host = str(IPv4Address(args["host"]))
    revision = args["revision"]
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        parser.error("require the exact candidate revision")
    for name in ("paramiko", "paramiko.transport"):
        logging.getLogger(name).disabled = True
    workspace = REMOTE + "-fixed-" + revision[:8]
    secret = password()
    results = []
    for mode, port in (("fullmesh-wrap-smoke", 30400), ("fullmesh-wrap-remaining", 30404)):
        result = run(host, secret, mode, "cqfix", "127.0.0.1", 0, port, workspace)
        results.append(result)
        if result.get("remote_exit") != 0:
            break
    ok = len(results) == 2 and all(row.get("remote_exit") == 0 for row in results)
    print(json.dumps({"revision": revision, "host": host, "results": results}, separators=(",", ":")),
          file=sys.stdout if ok else sys.stderr)
    return int(not ok)


if __name__ == "__main__":
    raise SystemExit(main())
