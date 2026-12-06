#!/usr/bin/env python3
"""Prepare and run pinned EP64 MegaMoE A/B benchmarks inside deepep_test on controller host 0."""
import argparse
import json
import logging
from pathlib import Path
import shlex
import sys

from ssh_util import load_pod_credentials, ssh_connect

PREPARE_REMOTE_PY = r"""
import json, pathlib, shlex, subprocess, sys, time

container = sys.argv[1]
repo_url = sys.argv[2]
workdir = sys.argv[3]
revisions = json.loads(sys.argv[4])
diag_path = pathlib.Path(sys.argv[5])
diag_path.parent.mkdir(parents=True, exist_ok=True)

inner = r'''
import json, os, pathlib, shlex, subprocess, sys, time

repo_url = sys.argv[1]
repo = pathlib.Path(sys.argv[2])
revisions = json.loads(sys.argv[3])
cache = pathlib.Path('/workspace/zzy/DeepGEMM-Ascend-public/.megamoe-runs/code')
python_bin = '/usr/local/python3.12.13/bin/python3.12'
git_helper = pathlib.Path('/workspace/zzy/DeepGEMM-Ascend-public/scripts/megamoe_git.sh')

def run_cmd(argv, cwd=None, timeout=300):
    env = {**os.environ, 'GIT_TERMINAL_PROMPT': '0'}
    p = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        tail = ((p.stdout or '') + '\n' + (p.stderr or '')).strip().splitlines()[-35:]
        raise RuntimeError(json.dumps({'cmd': argv[:6], 'rc': p.returncode, 'tail': tail}))
    return p.stdout

def git_cmd(args, cwd=None, timeout=180):
    prefix = ['bash', str(git_helper)] if git_helper.is_file() else ['git']
    return run_cmd(prefix + args, cwd=cwd, timeout=timeout)

repo.parent.mkdir(parents=True, exist_ok=True)
if not (repo / '.git').is_dir():
    git_cmd(['clone', repo_url, str(repo)], timeout=240)
else:
    git_cmd(['remote', 'set-url', 'origin', repo_url], cwd=str(repo), timeout=30)

git_cmd(['fetch', 'origin', 'develop/main', 'codex/combine-data-as-flag'], cwd=str(repo), timeout=180)

results = []
for branch, expected in revisions.items():
    git_cmd(['checkout', '-B', branch, f'origin/{branch}'], cwd=str(repo), timeout=60)
    actual = run_cmd(['git', 'rev-parse', 'HEAD'], cwd=str(repo), timeout=30).strip()
    if actual != expected:
        raise RuntimeError(f'COMMIT_MISMATCH:{branch}:{actual}!={expected}')
    t0 = time.monotonic()
    pkg_cmd = f'source /opt/deepgemm-ep64/etc/worker-env.sh && ' + shlex.join([
        'bash', str(repo / 'scripts/package_megamoe_run.sh'),
        str(repo), expected, python_bin, str(cache)
    ])
    out = run_cmd(['bash', '-lc', pkg_cmd], timeout=600)
    snap = out.strip().splitlines()[-1]
    results.append({
        'branch': branch,
        'commit': actual,
        'snapshot': snap,
        'elapsed_s': round(time.monotonic() - t0, 2),
    })

print(json.dumps({'status': 'PASS', 'repo': str(repo), 'prepared': results, 'npu_work_started': False}))
'''

p = subprocess.run(
    ['docker', 'exec', container, '/usr/bin/python3', '-c', inner, repo_url, workdir, json.dumps(revisions)],
    capture_output=True, text=True, timeout=900,
)
if p.returncode != 0:
    payload = {
        'status': 'FAIL',
        'rc': p.returncode,
        'stdout_tail': (p.stdout or '').splitlines()[-35:],
        'stderr_tail': (p.stderr or '').splitlines()[-35:],
        'npu_work_started': False,
    }
    diag_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(payload, ensure_ascii=False))
    sys.exit(2)
text = p.stdout.strip()
diag_path.write_text(text, encoding='utf-8')
print(text)
"""

RUN_REMOTE_PY = r"""
import csv, json, pathlib, re, shlex, subprocess, sys, time

container = sys.argv[1]
repo = sys.argv[2]
branch = sys.argv[3]
expected_commit = sys.argv[4]
timer_mode = int(sys.argv[5])
bs_list = json.loads(sys.argv[6])
combine_policy = sys.argv[7]
routing = sys.argv[8]
run_tag = sys.argv[9]
timeout_s = int(sys.argv[10])
log_prefix = sys.argv[11]
wait_timeout_s = int(sys.argv[12])
poll_interval_s = int(sys.argv[13])

results_dir = '/deepep-test/megamoe-ep64-results'
host_results_dir = pathlib.Path('/var/tmp/deepep-test-20261203/megamoe-ep64-results')
host_results_dir.mkdir(parents=True, exist_ok=True)
log_path = host_results_dir / f'{log_prefix}-{run_tag}.log'
diag_path = host_results_dir / f'{log_prefix}-{run_tag}.diag.json'

# Checkout exact branch & verify commit inside container
chk = subprocess.run(
    ['docker', 'exec', container, 'bash', '-lc',
     f'set -euo pipefail; cd {shlex.quote(repo)}; git checkout -f {shlex.quote(branch)}; '
     f'actual=$(git rev-parse HEAD); test "$actual" = {shlex.quote(expected_commit)}; echo "$actual"'],
    capture_output=True, text=True, timeout=60,
)
if chk.returncode != 0:
    payload = {
        'status': 'FAIL', 'stage': 'checkout', 'rc': chk.returncode,
        'stderr_tail': (chk.stderr or '').splitlines()[-20:],
        'npu_work_started': False,
    }
    diag_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(payload, ensure_ascii=False))
    sys.exit(2)

def master_npu_idle():
    for dev in range(8):
        try:
            p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)],
                               capture_output=True, text=True, timeout=8)
        except Exception:
            return False
        if p.returncode != 0 or p.stderr or 'No process in device.' not in p.stdout:
            return False
        if re.search(r'Process id\s*:', p.stdout, re.I):
            return False
    return True

def container_has_live_megamoe():
    p = subprocess.run(
        ['docker', 'exec', container, 'ps', '-eo', 'pid,stat,comm,args'],
        capture_output=True, text=True, timeout=15,
    )
    if p.returncode != 0:
        return True
    for line in p.stdout.splitlines()[1:]:
        if any(k in line for k in ('megamoe', 'test_mega_moe', 'deepgemm-ep64')) and 'ps -eo' not in line:
            if '<defunct>' not in line and ' Z ' not in line and ' Z+' not in line:
                return True
    return False

bs_args = [str(b) for b in bs_list]
cmd = [
    'docker', 'exec', '-w', results_dir, container,
    'bash', '-l', f'{repo}/scripts/launch_megamoe_ep64.sh',
    '--timer', str(timer_mode),
    '--bs', *bs_args,
    '--combine-policy', combine_policy,
    '--routing', routing,
]

wait_start = time.monotonic()
wait_polls = 0
busy_retries = 0
rc = 1
timed_out = False
elapsed = 0.0
log_lines = []

while True:
    if wait_timeout_s > 0:
        while container_has_live_megamoe() or not master_npu_idle():
            wait_polls += 1
            if time.monotonic() - wait_start >= wait_timeout_s:
                payload = {
                    'status': 'BUSY_TIMEOUT',
                    'branch': branch,
                    'commit': expected_commit,
                    'waited_s': round(time.monotonic() - wait_start, 2),
                    'wait_polls': wait_polls,
                    'busy_retries': busy_retries,
                    'npu_work_started': False,
                }
                diag_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
                print(json.dumps(payload, ensure_ascii=False))
                sys.exit(2)
            time.sleep(poll_interval_s)

    t0 = time.monotonic()
    with log_path.open('wb') as f:
        try:
            p = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, timeout=timeout_s)
            rc = p.returncode
            timed_out = False
        except subprocess.TimeoutExpired:
            rc = 124
            timed_out = True
    elapsed = round(time.monotonic() - t0, 2)
    log_text = log_path.read_text(errors='replace')
    log_lines = log_text.splitlines()

    busy_msg = (
        rc != 0 and elapsed < 45.0 and
        any(s in log_text for s in (
            'running NPU processes',
            'Another EP64 run',
            'lock is held',
            'Could not acquire',
            'Resource temporarily unavailable',
        ))
    )
    if busy_msg and wait_timeout_s > 0 and (time.monotonic() - wait_start) < wait_timeout_s:
        busy_retries += 1
        time.sleep(poll_interval_s)
        continue
    break

waited_s = round(time.monotonic() - wait_start - elapsed, 2)
out_dir_name = None
for line in log_lines:
    s = line.strip()
    if s.startswith(results_dir + '/megamoe_ep'):
        out_dir_name = pathlib.Path(s).name
        break

report = {
    'status': 'PASS' if rc == 0 else ('TIMED_OUT' if timed_out else 'FAIL'),
    'rc': rc,
    'branch': branch,
    'commit': expected_commit,
    'timer': timer_mode,
    'bs': bs_list,
    'combine_policy': combine_policy,
    'routing': routing,
    'waited_s': max(0.0, waited_s),
    'wait_polls': wait_polls,
    'busy_retries': busy_retries,
    'elapsed_s': elapsed,
    'log_file': str(log_path),
    'output_dir': str(host_results_dir / out_dir_name) if out_dir_name else None,
}

if out_dir_name:
    host_out = host_results_dir / out_dir_name
    pct_file = host_out / 'rank_max_percentiles.csv'
    if pct_file.is_file():
        with pct_file.open() as f:
            report['rank_max_percentiles'] = list(csv.DictReader(f))
    tsum_file = host_out / 'timer_summary.json'
    if tsum_file.is_file():
        try:
            tsum = json.loads(tsum_file.read_text())
            report['timer_summary_count'] = len(tsum) if isinstance(tsum, list) else 1
            if isinstance(tsum, list):
                by_bs = {}
                slowest_rank_by_bs = {}
                for row in tsum:
                    bs = str(row.get('bs') or row.get('tokens_per_rank') or row.get('case'))
                    ku = row.get('kernel_us')
                    rk = row.get('rank')
                    if ku is not None:
                        by_bs.setdefault(bs, []).append(ku)
                        if bs not in slowest_rank_by_bs or ku > slowest_rank_by_bs[bs][0]:
                            slowest_rank_by_bs[bs] = (ku, rk)
                report['timer_kernel_us_by_case'] = {
                    k: {'ranks': len(v), 'min': round(min(v), 2), 'p50': round(sorted(v)[len(v)//2], 2), 'max': round(max(v), 2),
                        'slowest_rank': slowest_rank_by_bs[k][1]}
                    for k, v in by_bs.items() if v
                }
                # Parse slowest rank's timer CSV per BS for exact per-family stage breakdown
                breakdown = {}
                for case_idx, bs_val in enumerate(bs_list, 1):
                    bs_key = str(bs_val)
                    if bs_key not in slowest_rank_by_bs:
                        continue
                    rk = int(slowest_rank_by_bs[bs_key][1])
                    csv_path = host_out / f'node{rk // 8:02d}' / f'case{case_idx:03d}_bs{bs_val}_shared1' / f'rank{rk:04d}_timer.csv'
                    if not csv_path.is_file():
                        continue
                    k_min = None
                    fams = {}
                    with csv_path.open() as f:
                        reader = csv.DictReader(f)
                        rows_list = list(reader)
                    for r in rows_list:
                        if r['family'] == 'KERNEL_TIMING':
                            st = int(r['start_cycle'])
                            if k_min is None or st < k_min:
                                k_min = st
                    if k_min is None:
                        continue
                    for r in rows_list:
                        fam = r['family']
                        st = (int(r['start_cycle']) - k_min) / 1000.0
                        en = (int(r['end_cycle']) - k_min) / 1000.0
                        dur = en - st
                        core_lane = (r['core'], r['lane'])
                        ent = fams.setdefault(fam, {'s': st, 'e': en, 'cnt': 0, 'core_sums': {}, 'max_dur': 0.0})
                        if st < ent['s']:
                            ent['s'] = st
                        if en > ent['e']:
                            ent['e'] = en
                        ent['cnt'] += 1
                        if dur > ent['max_dur']:
                            ent['max_dur'] = dur
                        ent['core_sums'][core_lane] = ent['core_sums'].get(core_lane, 0.0) + dur
                    breakdown[bs_key] = {
                        'rank': rk,
                        'families': {
                            fam: {
                                'start_us': round(v['s'], 2),
                                'end_us': round(v['e'], 2),
                                'span_us': round(v['e'] - v['s'], 2),
                                'core_sum_max_us': round(max(v['core_sums'].values()), 2),
                                'core_sum_avg_us': round(sum(v['core_sums'].values()) / len(v['core_sums']), 2),
                                'cnt': v['cnt'],
                            }
                            for fam, v in sorted(fams.items(), key=lambda kv: kv[1]['s'])
                        },
                    }
                if breakdown:
                    report['timer_stage_breakdown'] = breakdown
        except Exception as exc:
            report['timer_summary_parse_error'] = type(exc).__name__
    if rc != 0:
        worker_tails = {}
        for lf in sorted(host_out.glob('*.log'))[:4]:
            worker_tails[lf.name] = lf.read_text(errors='replace').splitlines()[-15:]
        if worker_tails:
            report['worker_log_tails'] = worker_tails

report['log_tail'] = log_lines[-25:]
diag_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps(report, ensure_ascii=False))
sys.exit(0 if rc == 0 else 2)
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    action = options["action"]
    controller = options.get("controller", "141.61.54.180")
    container = options.get("container", "deepep_test")
    log_prefix = options.get("log_prefix", "dhp-66b9b120")
    assert container == "deepep_test"

    logging.disable(logging.CRITICAL)
    hosts, user, password = load_pod_credentials()
    ctrl_idx = hosts.index(controller)

    with ssh_connect(ctrl_idx, hosts, user, password) as client:
        if action == "prepare":
            run_tag = options.get("run_tag", "prepare")
            diag_file = f"/var/tmp/deepep-test-20261203/megamoe-ep64-results/{log_prefix}-{run_tag}.diag.json"
            cmd = shlex.join([
                "python3", "-c", PREPARE_REMOTE_PY,
                container,
                options["repo_url"],
                options["workdir"],
                json.dumps(options["revisions"]),
                diag_file,
            ])
            stdin, out, err = client.exec_command(cmd, timeout=960)
        elif action in ("run", "wait_and_run"):
            timeout_s = int(options.get("timeout_s", 1500))
            wait_timeout_s = int(options.get("wait_timeout_s", 600 if action == "wait_and_run" else 0))
            poll_interval_s = int(options.get("poll_interval_s", 20))
            cmd = shlex.join([
                "python3", "-c", RUN_REMOTE_PY,
                container,
                options["workdir"],
                options["branch"],
                options["expected_commit"],
                str(int(options["timer"])),
                json.dumps(options["bs"]),
                options.get("combine_policy", "auto"),
                options.get("routing", "balanced"),
                options["run_tag"],
                str(timeout_s),
                log_prefix,
                str(wait_timeout_s),
                str(poll_interval_s),
            ])
            stdin, out, err = client.exec_command(cmd, timeout=timeout_s + wait_timeout_s + 90)
        else:
            raise ValueError(f"UNKNOWN_ACTION:{action}")
        stdin.close()
        raw = out.read(60000)
        errors = err.read(4096)
        rc = out.channel.recv_exit_status()
        if errors and not raw:
            print(json.dumps({"status": "FAIL", "rc": rc, "ssh_stderr": errors.decode("utf-8", "replace")[-1000:]}))
            return 2
        text = raw.decode("utf-8", "replace").strip()
        if not text:
            print(json.dumps({"status": "FAIL", "rc": rc, "reason": "EMPTY_STDOUT"}))
            return 2
        print(text)
        return rc


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error_type": type(exc).__name__}))
        raise SystemExit(2)
