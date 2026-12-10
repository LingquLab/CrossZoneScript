#!/usr/bin/env python3
"""True EP64 numerical & bit-exactness verification comparing base (501ed15b) vs candidate (897c7e44) on 94pod.

Runs across all 8 nodes x 8 NPUs = 64 ranks:
1. Syncs BOTH base and candidate snapshots to nodes 1..7.
2. Runs base (501ed15b):
   - balanced BS 32, 64, 128, 256 (mte) + balanced BS 32, 64, 128 (auto=urma v0)
   - skew BS 32, 64, 128 (mte)
   Saves per-rank BF16 SHA-256 & tensor stats (and raw .pt for exact diff if SHA ever differs).
3. Runs candidate (897c7e44):
   - balanced BS 32, 64, 128, 256 (auto -> mte for 32/64/128, urma for 256; plus forced mte for 256)
   - skew BS 32, 64, 128 (mte)
   - balanced rms_norm=1 eps=1e-6 BS 32, 128 (mte)
   Checks:
   - NaN-poisoned determinism across 3 repeated runs (bit-exact)
   - Exact cumulative expert stats on every rank
   - Bit-exact LL=1 == LL=0 for candidate MTE
   - Bit-exact (or max_abs / cos_sim) match against base (501ed15b) on all 64 ranks!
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


WORKER_PY = r"""
import hashlib, json, os, pathlib, sys
import torch
import torch.distributed as dist
import torch_npu

sys.path.insert(0, os.getcwd())
sys.path.insert(0, os.path.join(os.getcwd(), 'tests'))
import deep_gemm
from deep_gemm.mega.pod_union_policy import select_pod_union_flash_policy
from deep_gemm.testing.envs import init_dist
from test_mega_moe import MegaMoECase, check_output, sync_before_forward


def tensor_digest(t):
    raw = t.cpu().contiguous().view(torch.uint8).numpy().tobytes()
    return hashlib.sha256(raw).hexdigest()


def worker(local_rank, spec_path, out_dir):
    spec = json.loads(pathlib.Path(spec_path).read_text())
    rank, num_ranks, group = init_dist(local_rank, 8)
    out_root = pathlib.Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    records = []
    rank_hosts = [r // 8 for r in range(num_ranks)]

    # Allocate one shared base SymmBuffer (union_sync=None covers BS 32..256 mte & v0)
    max_tokens_all = max(bs for item in spec['cases'] for bs in item['tokens'])
    base_buf = deep_gemm.SymmBuffer(
        group, 384, max_tokens_all, 6, 5120, 2304,
        num_shared_experts=1, union_sync=None, union_port_ids=None)
    need_urma = any(
        select_pod_union_flash_policy(
            bs, ep=num_ranks, local_ranks=8, hidden=5120,
            intermediate_hidden=2304, experts=384, topk=6, shared=1,
            low_latency=True, force_mte=(item['combine_policy'] == 'mte')
        ).combine_urma
        for item in spec['cases'] for bs in item['tokens']
    )
    if need_urma:
        base_buf.prepare_combine_urma(rank_hosts)

    try:
        for item in spec['cases']:
            cname = item['name']
            routing = item['routing']
            policy_mode = item['combine_policy']
            rms_norm = bool(item.get('rms_norm', False))
            rms_eps = item.get('rms_eps', 1e-6 if rms_norm else None)
            check_ll0 = bool(item.get('check_ll0', False))
            tokens_list = item['tokens']

            policies = {
                bs: select_pod_union_flash_policy(
                    bs, ep=num_ranks, local_ranks=8, hidden=5120,
                    intermediate_hidden=2304, experts=384, topk=6, shared=1,
                    low_latency=True, force_mte=(policy_mode == 'mte'))
                for bs in tokens_list
            }
            max_bs = max(tokens_list)
            case = MegaMoECase(
                group, 5120, 2304, 384, 6, max_bs, 1,
                activation_clamp=10.0, with_baseline=False,
                base=base_buf, routing=routing,
                rms_norm=rms_norm, rms_eps=rms_eps, out_dtype=torch.bfloat16)

            def prepare_bs(bs, seed_offset=0):
                pol = policies[bs]
                case.buffer.destroy()
                case.combine_urma = pol.combine_urma
                case.buffer = deep_gemm.SymmBuffer(
                    group, 384, bs, 6, 5120, 2304,
                    num_shared_experts=1, base=base_buf)
                case.create_inputs(bs, seed_offset=seed_offset)
                return pol

            try:
                # Sharded dry-run JIT compilation across local 8 ranks
                deep_gemm._C.set_dry_run(True)
                try:
                    for bs in tokens_list[local_rank::8]:
                        pol = prepare_bs(bs, seed_offset=0)
                        case.run_fused(low_latency=True)
                        if rms_norm:
                            case.run_fused(use_rms_norm=False, low_latency=True)
                        if check_ll0 and not pol.combine_urma:
                            case.run_fused(low_latency=False)
                finally:
                    deep_gemm._C.set_dry_run(False)
                dist.barrier(group)

                for bs in tokens_list:
                    pol = prepare_bs(bs, seed_offset=0)
                    sync_before_forward(group)

                    stats = torch.arange(384 // num_ranks, device=case.y.device, dtype=torch.int32) + 17
                    expected_stats = stats.clone()
                    topk_idx = case.topk_idx.cpu().flatten()
                    topk_idx = topk_idx[(topk_idx >= 0) & (topk_idx < 384)]
                    recv_counts = torch.bincount(topk_idx, minlength=384).to(device=case.y.device, dtype=torch.int32)
                    dist.all_reduce(recv_counts, group=group)
                    recv_counts = recv_counts.reshape(num_ranks, -1)[rank]

                    first_out = None
                    for run_i in range(3):
                        case.y.fill_(float('nan'))
                        out = case.run_fused(stats, low_latency=True)
                        expected_stats += recv_counts
                        assert torch.isfinite(out).all(), f'{cname} bs={bs} rank={rank} non-finite on run {run_i}'
                        assert torch.equal(stats, expected_stats), f'{cname} bs={bs} rank={rank} stats mismatch'
                        if first_out is None:
                            first_out = out.clone()
                        else:
                            assert torch.equal(out.view(torch.int16), first_out.view(torch.int16)), (
                                f'{cname} bs={bs} rank={rank} non-deterministic on run {run_i}'
                            )

                    ll0_match = None
                    if check_ll0 and not pol.combine_urma:
                        alt = case.run_fused(out=torch.full_like(first_out, float('nan')), low_latency=False)
                        ll0_match = bool(torch.equal(alt.view(torch.int16), first_out.view(torch.int16)))
                        assert ll0_match, f'{cname} bs={bs} rank={rank} LL=1 != LL=0'

                    rms_ok = None
                    if rms_norm:
                        unnorm = case.run_fused(out=torch.full_like(first_out, float('nan')),
                                                use_rms_norm=False, low_latency=True)
                        check_output(first_out, unnorm, case.rms_weight, case.rms_eps)
                        rms_ok = True

                    digest = tensor_digest(first_out)
                    f32 = first_out.float()
                    records.append({
                        'case': cname,
                        'bs': bs,
                        'rank': rank,
                        'backend': pol.backend,
                        'combine_urma': pol.combine_urma,
                        'union_sync': pol.union_sync,
                        'sha256': digest,
                        'l2': float(f32.norm().item()),
                        'max_abs': float(f32.abs().max().item()),
                        'll0_bit_exact': ll0_match,
                        'rms_check_ok': rms_ok,
                    })
                    if rank == 0 and item.get('save_rank0'):
                        torch.save(first_out.cpu(), out_root / f'{cname}_bs{bs}_rank0.pt')
            finally:
                case.destroy()
                torch.npu.empty_cache()
    finally:
        base_buf.destroy()

    (out_root / f'rank{rank:04d}.json').write_text(json.dumps(records))
    dist.barrier(group)
    dist.destroy_process_group()


if __name__ == '__main__':
    torch.multiprocessing.spawn(worker, args=(sys.argv[1], sys.argv[2]), nprocs=8)
"""


CONTAINER_DRIVER = r"""
import concurrent.futures, fcntl, json, os, pathlib, shlex, subprocess, sys, time

ROOT = pathlib.Path('/workspace/codex-8767a12a-mte-ab')
RUN_DIR = pathlib.Path('/deepep-test/megamoe-ep64-results/codex-8767a12a-mte-ab/equiv-' + time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()))
RUN_DIR.mkdir(parents=True, exist_ok=True)
ENV = '/opt/deepgemm-ep64/etc/worker-env.sh'
HOSTS = pathlib.Path('/opt/deepgemm-ep64/etc/hosts').read_text().split()
SSH_OPTS = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'StrictHostKeyChecking=accept-new']

WORKER_SRC = __WORKER_SRC__

def shell(host, cmd, local):
    if local:
        return ['bash', '-lc', cmd]
    return ['ssh', *SSH_OPTS, host, shlex.join(['bash', '-lc', cmd])]

def get_snap(variant, prefix):
    c = ROOT / variant / '.megamoe-runs' / 'code'
    snaps = sorted(p for p in c.iterdir() if p.is_dir() and p.name.startswith(prefix))
    assert len(snaps) == 1, f'{variant}: expected 1 snapshot, got {snaps}'
    return snaps[0]

snaps = {
    'base': get_snap('base', '501ed15b'),
    'candidate': get_snap('candidate', '30127dd3'),
}

def sync_snap(snap):
    archive = pathlib.Path(str(snap) + '.tar.gz')
    def one(host):
        target = shlex.quote(str(snap))
        if subprocess.run(shell(host, f'test -d {target}', False)).returncode == 0:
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
        return dict(pool.map(one, HOSTS[1:]))

sync_info = {k: sync_snap(v) for k, v in snaps.items()}

# Push worker script to all nodes /tmp/megamoe_equiv_worker.py
worker_path = '/tmp/megamoe_equiv_worker.py'
def push_file(path, content):
    def one(host):
        local = (host == HOSTS[0])
        subprocess.run(shell(host, f'cat > {shlex.quote(path)}', local),
                       input=content.encode('utf-8'), check=True, timeout=30)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(one, HOSTS))

push_file(worker_path, WORKER_SRC)

def run_variant(variant, spec, timeout_s=500):
    vdir = RUN_DIR / variant
    vdir.mkdir(exist_ok=True)
    spec_path = f'/tmp/megamoe_equiv_spec_{variant}.json'
    push_file(spec_path, json.dumps(spec))
    snap = snaps[variant]
    jobs = {}
    logs = []
    t0 = time.monotonic()
    try:
        for node, host in enumerate(HOSTS):
            out_stage = str(vdir / f'node{node:02d}') if node == 0 else f'/tmp/megamoe_equiv_{RUN_DIR.name}_{variant}_n{node:02d}'
            pidfile = f'/tmp/dg_eq_{variant}_n{node}.pid'
            setup = [
                'set -e',
                f'source {shlex.quote(ENV)}',
                f'cd {shlex.quote(str(snap))}',
                'export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"',
                f'export MASTER_ADDR={shlex.quote(HOSTS[0])} MASTER_PORT=47831 WORLD_SIZE=8 RANK={node}',
                f'rm -rf {shlex.quote(out_stage)} && mkdir -p {shlex.quote(out_stage)}',
                f'setsid timeout -k 20s {timeout_s}s "$EP64_PYTHON" {shlex.quote(worker_path)} {shlex.quote(spec_path)} {shlex.quote(out_stage)} & child=$!',
                f'echo "$child" > {shlex.quote(pidfile)}',
                'wait "$child"',
                f'rm -f {shlex.quote(pidfile)}',
            ]
            logf = (vdir / f'node{node:02d}.log').open('wb')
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
            fn, rc = failed
            tail = (vdir / f'node{fn:02d}.log').read_text(errors='replace')[-1500:]
            return {'variant': variant, 'status': 'FAIL', 'failed_node': fn, 'rc': rc, 'wall_seconds': elapsed, 'log_tail': tail}
        # Pull rank json from nodes 1..7
        for node, host in enumerate(HOSTS[1:], 1):
            remote_stage = f'/tmp/megamoe_equiv_{RUN_DIR.name}_{variant}_n{node:02d}'
            subprocess.run(['scp', '-r', *SSH_OPTS, f'{host}:{remote_stage}', str(vdir / f'node{node:02d}')], check=True, timeout=60)
        # Load all 64 rank files
        all_recs = []
        for rank in range(64):
            p = vdir / f'node{rank // 8:02d}' / f'rank{rank:04d}.json'
            all_recs.extend(json.loads(p.read_text()))
        return {'variant': variant, 'status': 'PASS', 'wall_seconds': elapsed, 'records': all_recs}
    finally:
        for node, job in jobs.items():
            if job.poll() is None:
                pidfile = f'/tmp/dg_eq_{variant}_n{node}.pid'
                kill_cmd = f'if read -r p < {shlex.quote(pidfile)} 2>/dev/null; then kill -TERM -- "-$p" 2>/dev/null || true; sleep 2; kill -KILL -- "-$p" 2>/dev/null || true; rm -f {shlex.quote(pidfile)}; fi'
                try:
                    subprocess.run(shell(HOSTS[node], kill_cmd, node == 0), timeout=15, check=False)
                except Exception:
                    pass
                if job.poll() is None:
                    job.terminate()
        for job in jobs.values():
            try: job.wait(timeout=20)
            except Exception: pass
        for logf in logs:
            logf.close()

base_spec = {'cases': [
    {'name': 'bal_mte', 'routing': 'balanced', 'combine_policy': 'mte', 'tokens': [32, 64, 128, 256], 'save_rank0': True},
    {'name': 'bal_auto', 'routing': 'balanced', 'combine_policy': 'auto', 'tokens': [32, 64, 128, 256], 'save_rank0': True},
    {'name': 'skew_mte', 'routing': 'skew', 'combine_policy': 'mte', 'tokens': [32, 64, 128], 'save_rank0': True},
]}
cand_spec = {'cases': [
    {'name': 'bal_mte', 'routing': 'balanced', 'combine_policy': 'mte', 'tokens': [32, 64, 128, 256], 'check_ll0': True, 'save_rank0': True},
    {'name': 'bal_auto', 'routing': 'balanced', 'combine_policy': 'auto', 'tokens': [32, 64, 128, 256], 'save_rank0': True},
    {'name': 'skew_mte', 'routing': 'skew', 'combine_policy': 'mte', 'tokens': [32, 64, 128], 'check_ll0': True, 'save_rank0': True},
    {'name': 'bal_rms_mte', 'routing': 'balanced', 'combine_policy': 'mte', 'rms_norm': True, 'rms_eps': 1e-6, 'tokens': [32, 128]},
]}

with pathlib.Path('/opt/deepgemm-ep64/etc/run.lock').open('a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    local = subprocess.check_output(['npu-smi', 'info'], text=True)
    if local.count('No running processes found in NPU') != 8:
        print(json.dumps({'status': 'NOT_RUN', 'reason': 'master_busy'}))
        sys.exit(0)
    r_base = run_variant('base', base_spec, timeout_s=540)
    if r_base['status'] != 'PASS':
        out = {'status': 'FAIL', 'stage': 'base', 'sync': sync_info, 'base': r_base, 'results_dir': str(RUN_DIR)}
        (RUN_DIR / 'summary.json').write_text(json.dumps(out, indent=2))
        print(json.dumps(out))
        sys.exit(0)
    r_cand = run_variant('candidate', cand_spec, timeout_s=540)
    if r_cand['status'] != 'PASS':
        out = {'status': 'FAIL', 'stage': 'candidate', 'sync': sync_info, 'base_wall_s': r_base['wall_seconds'], 'candidate': r_cand, 'results_dir': str(RUN_DIR)}
        (RUN_DIR / 'summary.json').write_text(json.dumps(out, indent=2))
        print(json.dumps(out))
        sys.exit(0)

# Compare base vs candidate across all 64 ranks!
base_idx = {(r['case'], r['bs'], r['rank']): r for r in r_base['records']}
cand_idx = {(r['case'], r['bs'], r['rank']): r for r in r_cand['records']}

comparisons = []
all_exact = True
for cname, tokens in (('bal_mte', [32, 64, 128, 256]), ('bal_auto', [32, 64, 128, 256]), ('skew_mte', [32, 64, 128])):
    for bs in tokens:
        matched = 0
        max_l2_diff = 0.0
        ll0_ok = 0
        b_backend = base_idx[(cname, bs, 0)]['backend']
        c_backend = cand_idx[(cname, bs, 0)]['backend']
        for rank in range(64):
            b = base_idx[(cname, bs, rank)]
            c = cand_idx[(cname, bs, rank)]
            if b['sha256'] == c['sha256']:
                matched += 1
            max_l2_diff = max(max_l2_diff, abs(b['l2'] - c['l2']))
            if c.get('ll0_bit_exact') is True:
                ll0_ok += 1
        row = {
            'case': cname, 'bs': bs,
            'base_backend': b_backend, 'cand_backend': c_backend,
            'bit_exact_ranks': f'{matched}/64',
            'max_l2_diff': round(max_l2_diff, 6),
        }
        if cname in ('bal_mte', 'skew_mte'):
            row['cand_ll1_vs_ll0_exact'] = f'{ll0_ok}/64'
            if matched != 64 or ll0_ok != 64:
                all_exact = False
        if matched != 64:
            # Compute rank0 numerical diff using torch in subprocess
            diff_cmd = (
                'source /opt/deepgemm-ep64/etc/worker-env.sh && "$EP64_PYTHON" -c '
                + shlex.quote(
                    f"import json, torch; a=torch.load('{RUN_DIR}/base/node00/{cname}_bs{bs}_rank0.pt').float(); "
                    f"b=torch.load('{RUN_DIR}/candidate/node00/{cname}_bs{bs}_rank0.pt').float(); "
                    f"d=(a-b).abs(); cos=torch.nn.functional.cosine_similarity(a.flatten(), b.flatten(), dim=0).item(); "
                    f"print(json.dumps({{'max_abs': float(d.max()), 'mean_abs': float(d.mean()), 'cos': cos}}))"
                )
            )
            dp = subprocess.run(['bash', '-lc', diff_cmd], capture_output=True, text=True, timeout=60)
            if dp.returncode == 0:
                row['rank0_diff'] = json.loads(dp.stdout.strip().splitlines()[-1])
        comparisons.append(row)

rms_rows = []
for bs in (32, 128):
    ok_cnt = sum(1 for rank in range(64) if cand_idx[('bal_rms_mte', bs, rank)].get('rms_check_ok') is True)
    rms_rows.append({'case': 'bal_rms_mte', 'bs': bs, 'rms_check_ranks': f'{ok_cnt}/64'})
    if ok_cnt != 64:
        all_exact = False

out = {
    'status': 'PASS' if all_exact else 'CHECK_DIFF',
    'base_revision': '501ed15b12bf1fcaf4adbf1fccb9d38f9fc9293e',
    'cand_revision': '30127dd3e0fb41d086d8efe71242bfda51ea3731',
    'base_wall_seconds': r_base['wall_seconds'],
    'cand_wall_seconds': r_cand['wall_seconds'],
    'sync': sync_info,
    'results_dir': str(RUN_DIR),
    'comparisons': comparisons,
    'rms_checks': rms_rows,
}
(RUN_DIR / 'summary.json').write_text(json.dumps(out, indent=2))
print(json.dumps(out))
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
    poll_s = 5
    deadline = time.monotonic() + wait_limit
    consec_idle = 0
    counts = Counter()
    waited_s = 0.0
    t_wait = time.monotonic()
    while True:
        with ThreadPoolExecutor(max_workers=8) as pool:
            all_cards = list(pool.map(probe_node, range(8)))
        counts = Counter(c for row in all_cards for c in row)
        if counts["idle"] == 64:
            consec_idle += 1
            if consec_idle >= 2:
                waited_s = round(time.monotonic() - t_wait, 1)
                break
        else:
            consec_idle = 0
        if time.monotonic() >= deadline:
            print(json.dumps({"status": "NOT_RUN", "reason": "devices_not_all_idle_after_wait",
                              "waited_seconds": round(time.monotonic() - t_wait, 1),
                              "counts": dict(counts)}))
            return 0
        time.sleep(min(poll_s, max(1.0, deadline - time.monotonic())))

    container_script = CONTAINER_DRIVER.replace("__WORKER_SRC__", repr(WORKER_PY))
    driver = (
        "import json, subprocess\n"
        f"script = {container_script!r}\n"
        f"p = subprocess.run(['docker', 'exec', {CONTAINER!r}, '/usr/bin/python3', '-c', script], "
        "capture_output=True, text=True, timeout=1350)\n"
        "if p.stdout.strip():\n"
        "    print(p.stdout.strip())\n"
        "else:\n"
        "    print(json.dumps({'status': 'FAIL', 'rc': p.returncode, 'stderr': p.stderr[-1500:]}))\n"
    )
    r = ssh.run_python(0, driver, timeout=1400)
    if r.get("stdout", "").strip():
        print(r["stdout"].strip())
    else:
        print(json.dumps({"status": "FAIL", "error": r.get("error") or r.get("stderr", "")[-1500:]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
