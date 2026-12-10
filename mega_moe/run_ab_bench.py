#!/usr/bin/env python3
"""Run official EP64 A/B benchmarks via run_deployed_megamoe_ep64.py on 94pod.

Supports:
- timer=0 (msprof 30 formal iterations, rank-max Mean/P50/P95/P99 + span/cleanup if present)
- timer=1 (per-stage device timer breakdown across all 64 ranks)
Polite idle wait before launching; never disturbs foreign workloads.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import time

from ssh_util import PodSSH

CONTAINER = "deepep_test_ep64_94"

REMOTE_OCC = r"""
import json, re, subprocess
from concurrent.futures import ThreadPoolExecutor
def check(dev):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)],
                       capture_output=True, text=True, timeout=10)
    if p.returncode != 0: return 'unknown'
    if re.search(r'Process id\s*:\s*(\d+)', p.stdout, re.I): return 'busy'
    return 'idle' if 'No process in device.' in p.stdout else 'unknown'
with ThreadPoolExecutor(max_workers=8) as pool:
    print(json.dumps(list(pool.map(check, range(8)))))
"""


CONTAINER_BENCH = r"""
import csv, json, math, os, pathlib, signal, subprocess, sys, time

ROOT = pathlib.Path('/workspace/codex-8767a12a-mte-ab')
REVISIONS = {
    'base': '501ed15b12bf1fcaf4adbf1fccb9d38f9fc9293e',
    'candidate': '897c7e4491b0f588c2b830db266f4d5e6ae6ee5f',
}
SPEC = json.loads(sys.argv[1])
TAG = SPEC['segment']
RUN_ROOT = pathlib.Path('/deepep-test/megamoe-ep64-results/codex-8767a12a-mte-ab') / f'ab-{TAG}'
RUN_ROOT.mkdir(parents=True, exist_ok=False)


def quantile(ordered, q):
    pos = q * (len(ordered) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    return ordered[lo] + (pos - lo) * (ordered[hi] - ordered[lo])


def parse_timer0(output, batch_sizes):
    rows_out = []
    for case_idx, bs in enumerate(batch_sizes, 1):
        rank_durs = []
        rank_spans = []
        rank_clean = []
        has_span = True
        for rank in range(64):
            p = output / f'node{rank // 8:02d}' / f'case{case_idx:03d}_bs{bs}_shared1' / f'rank{rank:04d}_msprof.csv'
            with p.open() as f:
                recs = list(csv.DictReader(f))
            assert [int(r['iteration']) for r in recs] == list(range(1, 31)), f'bad iters {p}'
            durs = [float(r['duration_us']) for r in recs]
            assert all(math.isfinite(x) and x > 0 for x in durs)
            rank_durs.append(durs)
            if 'span_duration_us' in recs[0] and 'cleanup_duration_us' in recs[0]:
                rank_spans.append([float(r['span_duration_us']) for r in recs])
                rank_clean.append([float(r['cleanup_duration_us']) for r in recs])
            else:
                has_span = False
        maxima = [max(vals) for vals in zip(*rank_durs)]
        ordered = sorted(maxima)
        row = {
            'bs': bs,
            'verified_ranks': 64,
            'iterations': 30,
            'mean_us': round(sum(maxima) / len(maxima), 3),
            'p50_us': round(quantile(ordered, 0.50), 3),
            'p95_us': round(quantile(ordered, 0.95), 3),
            'p99_us': round(quantile(ordered, 0.99), 3),
            'min_us': round(ordered[0], 3),
            'max_us': round(ordered[-1], 3),
            'slowest_rank_mean_us': round(max(sum(d) / len(d) for d in rank_durs), 3),
        }
        if has_span and rank_spans:
            s_max = sorted(max(vals) for vals in zip(*rank_spans))
            c_max = [max(vals) for vals in zip(*rank_clean)]
            row['span_mean_us'] = round(sum(s_max) / len(s_max), 3)
            row['span_p50_us'] = round(quantile(s_max, 0.50), 3)
            row['cleanup_mean_us'] = round(sum(c_max) / len(c_max), 3)
        rows_out.append(row)
    return rows_out


def parse_timer1(output, batch_sizes):
    rows_out = []
    for case_idx, bs in enumerate(batch_sizes, 1):
        kernel_spans = []
        stage_rank_max = {}
        stage_rank_mean = {}
        for rank in range(64):
            p = output / f'node{rank // 8:02d}' / f'case{case_idx:03d}_bs{bs}_shared1' / f'rank{rank:04d}_timer.json'
            trace = json.loads(p.read_text())
            meta = trace['metadata']
            kernel_spans.append(float(meta['kernel_span_us']))
            # Aggregate per-stage durations across cores on this rank
            by_name = {}
            for ev in trace.get('traceEvents', []):
                if ev.get('ph') == 'X' and 'dur' in ev and 'name' in ev:
                    by_name.setdefault(ev['name'], []).append(float(ev['dur']))
            for name, durs in by_name.items():
                stage_rank_max.setdefault(name, []).append(max(durs))
                stage_rank_mean.setdefault(name, []).append(sum(durs) / len(durs))
        ks_ord = sorted(kernel_spans)
        stages_summary = {}
        for name in sorted(stage_rank_max):
            rmax = stage_rank_max[name]
            rmean = stage_rank_mean[name]
            stages_summary[name] = {
                'rank_max_of_core_max_us': round(max(rmax), 2),
                'rank_p50_of_core_max_us': round(quantile(sorted(rmax), 0.50), 2),
                'rank_mean_of_core_mean_us': round(sum(rmean) / len(rmean), 2),
            }
        rows_out.append({
            'bs': bs,
            'verified_ranks': 64,
            'kernel_span_max_us': round(max(kernel_spans), 2),
            'kernel_span_p50_us': round(quantile(ks_ord, 0.50), 2),
            'kernel_span_mean_us': round(sum(kernel_spans) / len(kernel_spans), 2),
            'stages': stages_summary,
        })
    return rows_out


completed = []
for item in SPEC['runs']:
    name = item['name']
    variant = item['variant']
    policy = item['combine_policy']
    timer = int(item['timer'])
    batch_sizes = list(item['bs'])
    rev = REVISIONS[variant]
    src = ROOT / variant
    actual_rev = subprocess.check_output(['git', '-C', str(src), 'rev-parse', 'HEAD'], text=True).strip()
    assert actual_rev == rev, f'rev mismatch for {variant}: {actual_rev}'

    rdir = RUN_ROOT / name
    rdir.mkdir(exist_ok=False)
    entry = src / 'scripts/run_deployed_megamoe_ep64.py'
    argv = [
        '/usr/bin/python3', str(entry),
        '--timer', str(timer),
        '--bs', *[str(x) for x in batch_sizes],
        '--combine-policy', policy,
        '--routing', 'balanced',
        '--timeout', '360',
    ]
    log_path = rdir / 'controller.log'
    t0 = time.monotonic()
    with log_path.open('wb') as lf:
        p = subprocess.Popen(argv, cwd=rdir, stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            p.wait(timeout=700)
        except subprocess.TimeoutExpired:
            p.terminate()
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait(timeout=5)
            completed.append({
                'name': name, 'variant': variant, 'revision': rev, 'combine_policy': policy,
                'timer': timer, 'bs': batch_sizes, 'status': 'TIMEOUT',
                'wall_seconds': round(time.monotonic() - t0, 2),
                'log_tail': log_path.read_text(errors='replace')[-1500:],
            })
            break
    elapsed = round(time.monotonic() - t0, 2)
    if p.returncode != 0:
        completed.append({
            'name': name, 'variant': variant, 'revision': rev, 'combine_policy': policy,
            'timer': timer, 'bs': batch_sizes, 'status': 'FAIL', 'rc': p.returncode,
            'wall_seconds': elapsed,
            'log_tail': log_path.read_text(errors='replace')[-1500:],
        })
        break
    outs = sorted(rdir.glob(f'megamoe_ep64_timer{timer}_*'))
    assert len(outs) == 1 and outs[0].is_dir(), f'Unexpected output dirs in {rdir}: {outs}'
    out_dir = outs[0]
    sync = json.loads((out_dir / 'code_sync.json').read_text())
    assert sync['commit'] == rev
    cfg = json.loads((out_dir / 'config.json').read_text())
    assert cfg['combine_policy'] == policy and cfg['clock_align'] == 1 and cfg['low_latency'] == 1
    metrics = parse_timer0(out_dir, batch_sizes) if timer == 0 else parse_timer1(out_dir, batch_sizes)
    completed.append({
        'name': name,
        'variant': variant,
        'revision': rev,
        'combine_policy': policy,
        'timer': timer,
        'status': 'PASS',
        'wall_seconds': elapsed,
        'output_dir': str(out_dir),
        'metrics': metrics,
    })

overall = 'PASS' if len(completed) == len(SPEC['runs']) and all(x['status'] == 'PASS' for x in completed) else 'FAIL'
report = {'status': overall, 'segment': TAG, 'run_root': str(RUN_ROOT), 'runs': completed}
(RUN_ROOT / 'summary.json').write_text(json.dumps(report, indent=2))
print(json.dumps(report))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))
    ssh = PodSSH(target_host=args.get("controller", "141.61.94.99"))

    def probe_node(idx):
        r = ssh.run_python(idx, REMOTE_OCC, timeout=30)
        return json.loads(r["stdout"]) if r.get("ok") else ["unknown"] * 8

    wait_limit = int(args.get("wait_idle_seconds", 600))
    deadline = time.monotonic() + wait_limit
    consec_idle = 0
    t_wait = time.monotonic()
    while True:
        with ThreadPoolExecutor(max_workers=8) as pool:
            all_cards = list(pool.map(probe_node, range(8)))
        counts = Counter(c for row in all_cards for c in row)
        if counts["idle"] == 64:
            consec_idle += 1
            if consec_idle >= 2:
                break
        else:
            consec_idle = 0
        if time.monotonic() >= deadline:
            print(json.dumps({"status": "NOT_RUN", "reason": "devices_not_all_idle_after_wait",
                              "waited_seconds": round(time.monotonic() - t_wait, 1),
                              "counts": dict(counts)}))
            return 0
        time.sleep(min(5.0, max(1.0, deadline - time.monotonic())))

    spec = {"segment": args["segment"], "runs": args["runs"]}
    spec_json = json.dumps(spec)
    driver = (
        "import json, subprocess\n"
        f"script = {CONTAINER_BENCH!r}\n"
        f"spec_json = {spec_json!r}\n"
        f"p = subprocess.run(['docker', 'exec', {CONTAINER!r}, '/usr/bin/python3', '-c', script, spec_json], "
        "capture_output=True, text=True, timeout=1650)\n"
        "if p.stdout.strip():\n"
        "    print(p.stdout.strip())\n"
        "else:\n"
        "    print(json.dumps({'status': 'FAIL', 'rc': p.returncode, 'stderr': p.stderr[-1500:]}))\n"
    )
    r = ssh.run_python(0, driver, timeout=1700)
    if r.get("stdout", "").strip():
        print(r["stdout"].strip())
    else:
        print(json.dumps({"status": "FAIL", "error": r.get("error") or r.get("stderr", "")[-1500:]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
