"""Probe all 8 A5 hosts for NPU idle status + env, upload urma_bench sources, and build .so."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
import json
from pathlib import Path
import sys
import time

from common import (
    JOB_DIR,
    make_source_tarball,
    password,
    probe_host,
    silence_paramiko,
    upload_and_build_host,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(h)) for h in args["hosts"]]
    build_all = bool(args.get("build_all", True))

    silence_paramiko()
    secret = password()
    stage_dir = Path.cwd() / "urma-bench-probe-build"
    stage_dir.mkdir(exist_ok=True)

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=min(len(hosts), 8)) as pool:
        probes = list(pool.map(lambda h: probe_host(h, secret), hosts))

    idle_hosts = [p["host"] for p in probes if p.get("idle")]
    reachable_hosts = [p["host"] for p in probes if p.get("ssh_ok") and p.get("has_gxx") and p.get("cann")]

    if build_all:
        build_targets = reachable_hosts
    else:
        build_targets = idle_hosts[:2] if len(idle_hosts) >= 2 else reachable_hosts[:2]

    archive, digest = make_source_tarball(stage_dir / "source.tar.gz")
    builds = []
    if build_targets:
        with ThreadPoolExecutor(max_workers=min(len(build_targets), 8)) as pool:
            builds = list(pool.map(lambda h: upload_and_build_host(h, secret, archive, digest, stage_dir), build_targets))

    elapsed = round(time.monotonic() - t0, 2)
    built_ok = [b["host"] for b in builds if b.get("ok")]
    summary = {
        "job_dir": JOB_DIR,
        "source_sha256": digest,
        "elapsed_s": elapsed,
        "idle_hosts": idle_hosts,
        "built_ok_hosts": built_ok,
        "probes": probes,
        "builds": builds,
    }
    (stage_dir / "probe_and_build.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    payload = json.dumps(summary, separators=(",", ":"))
    if len(built_ok) >= 2:
        print(payload, flush=True)
        return 0
    print(payload[:2800], file=sys.stderr, flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
