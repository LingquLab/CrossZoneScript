#!/usr/bin/env python3
"""Read-only diagnostic reader for saved EP64 logs, diag JSONs, and results."""
import argparse
import json
import logging
from pathlib import Path
import shlex

from ssh_util import load_pod_credentials, ssh_connect

REMOTE_READ_PY = r"""
import csv, json, pathlib, re, sys

log_prefix = sys.argv[1]
run_tag = sys.argv[2]
max_lines = min(int(sys.argv[3]), 20)
base = pathlib.Path('/var/tmp/deepep-test-20261203/megamoe-ep64-results')
log_path = base / f'{log_prefix}-{run_tag}.log'
diag_path = base / f'{log_prefix}-{run_tag}.diag.json'

def clean(line):
    line = re.sub(r'/\S+/include/deep_gemm/', 'dg/', line)
    line = re.sub(r'/\S+/code/[0-9a-f-]+/', 'snap/', line)
    s = re.sub(r'[^A-Za-z0-9_.:/\-+=\s,()\[\]]+', ' ', line).strip()
    return re.sub(r'\s+', ' ', s)[:180]

def pick_errors(lines, limit):
    pat = re.compile(r'error|fail|assert|timeout|exception|traceback|fatal|mismatch|abort', re.I)
    hits = [clean(l) for l in lines if pat.search(l)]
    if hits:
        return hits[-limit:]
    return [clean(l) for l in lines[-min(limit, 8):]]

report = {
    'log_prefix': log_prefix,
    'run_tag': run_tag,
    'log_exists': log_path.is_file(),
    'diag_exists': diag_path.is_file(),
}
if diag_path.is_file():
    try:
        d = json.loads(diag_path.read_text(errors='replace'))
        report['diag_summary'] = {
            k: d[k] for k in ('status', 'rc', 'branch', 'commit', 'timer', 'elapsed_s', 'waited_s', 'output_dir', 'rank_max_percentiles', 'timer_kernel_us_by_case')
            if k in d
        }
    except Exception:
        report['diag_parse_error'] = True
if log_path.is_file():
    lines = log_path.read_text(errors='replace').splitlines()
    report['log_lines'] = len(lines)
    report['log_errors'] = pick_errors(lines, max_lines)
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
        worker_errs = {}
        for lf in sorted(out_dir.glob('*.log'))[:3]:
            ls = lf.read_text(errors='replace').splitlines()
            worker_errs[lf.name] = pick_errors(ls, min(max_lines, 10))
        if worker_errs:
            report['worker_errors'] = worker_errs
print(json.dumps(report, ensure_ascii=False)[:4000])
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
