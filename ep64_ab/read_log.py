#!/usr/bin/env python3
"""Read-only diagnostic reader for saved EP64 logs, diag JSONs, and results."""
import argparse
import json
import logging
from pathlib import Path
import shlex

from ssh_util import load_pod_credentials, ssh_connect

REMOTE_READ_PY = r"""
import csv, json, pathlib, sys

log_prefix = sys.argv[1]
run_tag = sys.argv[2]
max_lines = int(sys.argv[3])
base = pathlib.Path('/var/tmp/deepep-test-20261203/megamoe-ep64-results')
log_path = base / f'{log_prefix}-{run_tag}.log'
diag_path = base / f'{log_prefix}-{run_tag}.diag.json'
report = {
    'log_prefix': log_prefix,
    'run_tag': run_tag,
    'log_exists': log_path.is_file(),
    'diag_exists': diag_path.is_file(),
}
if diag_path.is_file():
    try:
        report['diag'] = json.loads(diag_path.read_text(errors='replace'))
    except Exception:
        report['diag_tail'] = diag_path.read_text(errors='replace').splitlines()[-max_lines:]
if log_path.is_file():
    lines = log_path.read_text(errors='replace').splitlines()
    report['log_lines'] = len(lines)
    report['log_tail'] = lines[-max_lines:]
    out_dir = None
    for line in lines:
        s = line.strip()
        if s.startswith('/deepep-test/megamoe-ep64-results/megamoe_ep'):
            out_dir = base / pathlib.Path(s).name
            break
    if out_dir and out_dir.is_dir():
        report['output_dir'] = str(out_dir)
        pct = out_dir / 'rank_max_percentiles.csv'
        if pct.is_file():
            with pct.open() as f:
                report['rank_max_percentiles'] = list(csv.DictReader(f))
        logs = {}
        for lf in sorted(out_dir.glob('*.log'))[:6]:
            ls = lf.read_text(errors='replace').splitlines()
            logs[lf.name] = ls[-min(max_lines, 30):]
        report['dir_logs'] = logs
print(json.dumps(report, ensure_ascii=False))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    controller = options.get("controller", "141.61.54.180")
    log_prefix = options.get("log_prefix", "dhp-66b9b120")
    run_tag = options["run_tag"]
    max_lines = int(options.get("max_lines", 60))

    logging.disable(logging.CRITICAL)
    hosts, user, password = load_pod_credentials()
    ctrl_idx = hosts.index(controller)
    with ssh_connect(ctrl_idx, hosts, user, password) as client:
        cmd = shlex.join(["python3", "-c", REMOTE_READ_PY, log_prefix, run_tag, str(max_lines)])
        stdin, out, err = client.exec_command(cmd, timeout=30)
        stdin.close()
        raw = out.read(60000)
        errors = err.read(2048)
        rc = out.channel.recv_exit_status()
        assert rc == 0 and not errors
        print(raw.decode("utf-8", "replace").strip())
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error_type": type(exc).__name__}))
        raise SystemExit(2)
