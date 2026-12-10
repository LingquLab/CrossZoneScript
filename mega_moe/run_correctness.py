#!/usr/bin/env python3
"""Run EP64 numerical & bit-exactness correctness checks for candidate (897c7e44) on 94pod.

Checks:
1. All 64 cards idle across 8 nodes before launching.
2. Syncs packaged candidate snapshot to nodes 1..7 and verifies import.
3. Runs test_mega_moe.py across all 64 ranks:
   - Case A: balanced, --low-latency auto --combine-policy mte --num-tokens 32 64 128 256
     (verifies BiSheng device compile, bit-exact LL=1 == LL=0, NaN-poisoned determinism, expert stats)
   - Case B: skew, --low-latency 1 --combine-policy mte --num-tokens 32 64 128
     (stress-tests hot-expert >64 M-block fallback & zero-block kPreCombineStoresDone fence)
   - Case C: balanced, --low-latency 1 --combine-policy mte --rms-norm 1 --num-tokens 32 128
     (verifies RMSNorm path where overlap is disabled & ub_src_metadata cache is active)
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import time

from ssh_util import PodSSH

CONTAINER = "deepep_test_ep64_94"

REMOTE_OCCUPANCY = r"""
import json, re, subprocess
from concurrent.futures import ThreadPoolExecutor
def check(dev):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)],
                       capture_output=True, text=True, timeout=10)
    if p.returncode != 0:
        return 'unknown'
    if re.search(r'Process id\s*:\s*(\d+)', p.stdout, re.I):
        return 'busy'
    return 'idle' if 'No process in device.' in p.stdout else 'unknown'
with ThreadPoolExecutor(max_workers=8) as pool:
    print(json.dumps(list(pool.map(check, range(8)))))
"""


CONTAINER_CORRECTNESS = r"""
import concurrent.futures, fcntl, json, os, pathlib, shlex, signal, subprocess, sys, time

ROOT = pathlib.Path('/workspace/codex-8767a12a-mte-ab')
RESULTS = pathlib.Path('/deepep-test/megamoe-ep64-results/codex-8767a12a-mte-ab/correctness-' + time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()))
RESULTS.mkdir(parents=True, exist_ok=True)
ENV = '/opt/deepgemm-ep64/etc/worker-env.sh'
HOSTS = pathlib.Path('/opt/deepgemm-ep64/etc/hosts').read_text().split()
assert len(HOSTS) == 8
SSH_OPTS = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'StrictHostKeyChecking=accept-new']

def shell(host, cmd, local):
    if local:
        return ['bash', '-lc', cmd]
    return ['ssh', *SSH_OPTS, host, shlex.join(['bash', '-lc', cmd])]

# Locate candidate snapshot
cand_cache = ROOT / 'candidate' / '.megamoe-runs' / 'code'
snaps = sorted([p for p in cand_cache.iterdir() if p.is_dir() and p.name.startswith('897c7e44')])
assert len(snaps) == 1, f'Expected 1 candidate snapshot, got {snaps}'
snap = snaps[0]
archive = pathlib.Path(str(snap) + '.tar.gz')
assert archive.is_file()

# Sync snapshot to nodes 1..7
def sync_host(host):
    target = shlex.quote(str(snap))
    probe = subprocess.run(shell(host, f'test -d {target}', False)).returncode
    if probe == 0:
        return host, 'cached'
    install = '\n'.join([
        'set -eu',
        f'mkdir -p {shlex.quote(str(snap.parent))}',
        f'tmp=$(mktemp -d {shlex.quote(str(snap.parent / ".recv.XXXXXXXX"))})',
        "trap 'rm -rf -- \"$tmp\"' EXIT",
        'tar -xzf - -C "$tmp"',
        f'mv -T "$tmp" {target} || test -d {target}',
    ])
    with archive.open('rb') as f:
        subprocess.run(shell(host, install, False), stdin=f, check=True, timeout=180)
    return host, 'synced'

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    sync_states = dict(pool.map(sync_host, HOSTS[1:]))

def run_ep64_case(case_name, extra_args, timeout_s=420):
    cdir = RESULTS / case_name
    cdir.mkdir(exist_ok=True)
    jobs = {}
    logs = []
    t0 = time.monotonic()
    try:
        for node, host in enumerate(HOSTS):
            pidfile = f'/tmp/dg_corr_{case_name}_n{node}.pid'
            cmd_args = [
                '"$EP64_PYTHON"', 'tests/test_mega_moe.py',
                '--num-processes', '8',
                '--hidden', '5120', '--intermediate-hidden', '2304',
                '--num-experts', '384', '--num-topk', '6', '--num-shared-experts', '1',
                '--activation-clamp', '10',
                '--skip-baseline', '--skip-prof',
                *[shlex.quote(str(a)) for a in extra_args],
            ]
            setup = [
                'set -e',
                f'source {shlex.quote(ENV)}',
                f'cd {shlex.quote(str(snap))}',
                'export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"',
                f'export MASTER_ADDR={shlex.quote(HOSTS[0])} MASTER_PORT=47831 WORLD_SIZE=8 RANK={node}',
                f'setsid timeout -k 20s {timeout_s}s ' + ' '.join(cmd_args) + ' & child=$!',
                f'echo "$child" > {shlex.quote(pidfile)}',
                'wait "$child"',
                f'rm -f {shlex.quote(pidfile)}',
            ]
            logf = (cdir / f'node{node:02d}.log').open('wb')
            logs.append(logf)
            jobs[node] = subprocess.Popen(shell(host, '\n'.join(setup), node == 0), stdout=logf, stderr=subprocess.STDOUT)

        pending = set(jobs)
        failed = None
        while pending:
            for node in list(pending):
                rc = jobs[node].poll()
                if rc is not None:
                    pending.remove(node)
                    if rc != 0 and failed is None:
                        failed = (node, rc)
                        break
            if failed is not None:
                break
            if pending:
                time.sleep(1)
        elapsed = round(time.monotonic() - t0, 2)
        if failed is not None:
            node, rc = failed
            return {'case': case_name, 'status': 'FAIL', 'failed_node': node, 'rc': rc, 'wall_seconds': elapsed}
        return {'case': case_name, 'status': 'PASS', 'wall_seconds': elapsed}
    finally:
        for node, job in jobs.items():
            if job.poll() is None:
                pidfile = f'/tmp/dg_corr_{case_name}_n{node}.pid'
                kill_cmd = f'if read -r p < {shlex.quote(pidfile)} 2>/dev/null; then kill -TERM -- "-$p" 2>/dev/null || true; sleep 2; kill -KILL -- "-$p" 2>/dev/null || true; rm -f {shlex.quote(pidfile)}; fi'
                try:
                    subprocess.run(shell(HOSTS[node], kill_cmd, node == 0), timeout=15, check=False)
                except Exception:
                    pass
                if job.poll() is None:
                    job.terminate()
        for job in jobs.values():
            try:
                job.wait(timeout=20)
            except Exception:
                pass
        for logf in logs:
            logf.close()

cases_spec = [
    ('balanced_ll_auto_mte', ['--routing', 'balanced', '--low-latency', 'auto', '--combine-policy', 'mte', '--num-correctness-tests', '3', '--num-tokens', '32', '64', '128', '256']),
    ('skew_ll1_mte', ['--routing', 'skew', '--low-latency', '1', '--combine-policy', 'mte', '--num-correctness-tests', '2', '--num-tokens', '32', '64', '128']),
    ('balanced_rmsnorm_mte', ['--routing', 'balanced', '--low-latency', '1', '--combine-policy', 'mte', '--rms-norm', '1', '--num-correctness-tests', '2', '--num-tokens', '32', '128']),
]

results = []
with pathlib.Path('/opt/deepgemm-ep64/etc/run.lock').open('a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    # Master & worker idle check inside lock
    local = subprocess.check_output(['npu-smi', 'info'], text=True)
    if local.count('No running processes found in NPU') != 8:
        print(json.dumps({'status': 'NOT_RUN', 'reason': 'master_busy'}))
        sys.exit(0)
    for cname, cargs in cases_spec:
        r = run_ep64_case(cname, cargs, timeout_s=420)
        # Attach node0 tail (capped)
        n0log = (RESULTS / cname / 'node00.log').read_text(errors='replace')
        r['node0_tail'] = n0log[-1200:]
        if r['status'] != 'PASS' and r.get('failed_node', 0) != 0:
            fn = r['failed_node']
            r['failed_node_tail'] = (RESULTS / cname / f'node{fn:02d}.log').read_text(errors='replace')[-1500:]
        results.append(r)
        if r['status'] != 'PASS':
            break

overall = 'PASS' if all(x['status'] == 'PASS' for x in results) and len(results) == len(cases_spec) else 'FAIL'
out = {
    'status': overall,
    'revision': '897c7e4491b0f588c2b830db266f4d5e6ae6ee5f',
    'sync_states': sync_states,
    'results_dir': str(RESULTS),
    'cases': results,
}
(RESULTS / 'summary.json').write_text(json.dumps(out, indent=2))
print(json.dumps(out))
sys.exit(0 if overall == 'PASS' else 1)
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))
    ssh = PodSSH(target_host=args.get("controller", "141.61.94.99"))

    def probe_node(idx):
        r = ssh.run_python(idx, REMOTE_OCCUPANCY, timeout=30)
        return json.loads(r["stdout"]) if r.get("ok") else ["unknown"] * 8

    with ThreadPoolExecutor(max_workers=8) as pool:
        all_cards = list(pool.map(probe_node, range(8)))
    counts = Counter(c for row in all_cards for c in row)
    if counts["idle"] != 64:
        print(json.dumps({"status": "NOT_RUN", "reason": "devices_not_all_idle", "counts": dict(counts)}))
        return 0

    driver = (
        "import json, subprocess, sys\n"
        f"script = {CONTAINER_CORRECTNESS!r}\n"
        f"p = subprocess.run(['docker', 'exec', {CONTAINER!r}, '/usr/bin/python3', '-c', script], "
        "capture_output=True, text=True, timeout=1400)\n"
        "if p.stdout.strip():\n"
        "    print(p.stdout.strip())\n"
        "else:\n"
        "    print(json.dumps({'status': 'FAIL', 'rc': p.returncode, 'stderr': p.stderr[-1500:]}))\n"
        "sys.exit(p.returncode)\n"
    )
    r = ssh.run_python(0, driver, timeout=1450)
    if r.get("stdout", "").strip():
        print(r["stdout"].strip())
    else:
        print(json.dumps({"status": "FAIL", "error": r.get("error") or r.get("stderr", "")[-1500:]}))
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
