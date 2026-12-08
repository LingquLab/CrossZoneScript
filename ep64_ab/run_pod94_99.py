#!/usr/bin/env python3
"""Stage, prepare, run paired EP64 A/B + timer=1, and verify bit-exact accuracy on the 141.61.94.99 Pod."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import time

from probe_pod94_99 import parse_9499_hosts
from ssh_util import load_paramiko

CONTAINER_NAME = "deepep_test_zzy"
PYTHON_BIN = "/usr/local/python3.12.16/bin/python3"
SHARE_ROOT = "/mnt/share/megamoe_ep64_v10"
ENV_FILE = f"{SHARE_ROOT}/worker_env.sh"
MASTER_DATA_IP = "173.27.3.99"

WORKER_ENV_SH = """#!/usr/bin/env bash
source /usr/local/Ascend/cann-9.3.0/set_env.sh
export HCCL_SOCKET_IFNAME=data0.173
export GLOO_SOCKET_IFNAME=data0.173
export TP_SOCKET_IFNAME=data0.173
export HCCL_HOST_SOCKET_PORT_RANGE=auto
export HCCL_CONNECT_TIMEOUT=1800
export HCCL_EXEC_TIMEOUT=1800
export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7
export OMP_NUM_THREADS=1
export DG_JIT_CACHE_DIR=/tmp/megamoe-ep64-jit-cache
mkdir -p "$DG_JIT_CACHE_DIR"
"""


def ssh_connect_host(host, user, password, attempts=3):
    paramiko = load_paramiko()
    last_exc = None
    for attempt in range(1, attempts + 1):
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(
                host, username=user, password=password,
                look_for_keys=False, allow_agent=False,
                timeout=12, banner_timeout=15, auth_timeout=30,
            )
            tr = client.get_transport()
            if tr is not None:
                tr.set_keepalive(15)
            return client
        except Exception as exc:
            client.close()
            last_exc = exc
            if attempt < attempts:
                time.sleep(2 * attempt)
    raise last_exc


def run_local(cmd, cwd=None, timeout=240):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"local_cmd_failed:{cmd[:4]}:{p.returncode}:{(p.stderr or p.stdout)[-240:]}")
    return p.stdout


def build_and_upload_bundles(ctrl, repo_url, upstream_url, revisions, bundle_name):
    bdir = Path(tempfile.gettempdir()) / "megamoe-ep64-bundles"
    bdir.mkdir(parents=True, exist_ok=True)

    # 1. Main repo bundle
    cache = Path(tempfile.gettempdir()) / "megamoe-ep64-deepgemm-src"
    if not (cache / ".git").is_dir():
        run_local(["git", "clone", repo_url, str(cache)], timeout=240)
    else:
        run_local(["git", "remote", "set-url", "origin", repo_url], cwd=str(cache), timeout=30)
    remotes = run_local(["git", "remote"], cwd=str(cache), timeout=30).splitlines()
    if "upstream" not in remotes:
        run_local(["git", "remote", "add", "upstream", upstream_url], cwd=str(cache), timeout=30)
    run_local(["git", "fetch", "origin", "--prune"], cwd=str(cache), timeout=180)
    run_local(["git", "fetch", "upstream", "develop/main"], cwd=str(cache), timeout=180)
    for branch, rev in revisions.items():
        run_local(["git", "branch", "-f", branch, rev], cwd=str(cache), timeout=30)
        actual = run_local(["git", "rev-parse", branch], cwd=str(cache), timeout=30).strip()
        if actual != rev:
            raise RuntimeError(f"GREEN_SHA_MISMATCH:{branch}:{actual}!={rev}")
    main_bpath = bdir / bundle_name
    run_local(["git", "bundle", "create", str(main_bpath), *revisions.keys()], cwd=str(cache), timeout=120)

    # 2. Submodule bundles (reuse if already built in temp)
    sub_specs = [
        ("deep-jit.bundle", "megamoe-ep64-deepjit-src", "https://github.com/deepseek-ai/DeepJIT.git"),
        ("magic_enum.bundle", "megamoe-ep64-magicenum-src", "https://github.com/Neargye/magic_enum.git"),
    ]
    to_upload = [(bundle_name, main_bpath)]
    for bname, cname, url in sub_specs:
        bp = bdir / bname
        if not bp.is_file() or bp.stat().st_size < 1000:
            sc = Path(tempfile.gettempdir()) / cname
            if not (sc / ".git").is_dir():
                run_local(["git", "clone", url, str(sc)], timeout=180)
            else:
                run_local(["git", "fetch", "origin", "--prune"], cwd=str(sc), timeout=120)
            run_local(["git", "bundle", "create", str(bp), "--all"], cwd=str(sc), timeout=120)
        to_upload.append((bname, bp))

    remote_bdir = f"{SHARE_ROOT}/bundles"
    stdin, out, err = ctrl.exec_command(shlex.join(["mkdir", "-p", remote_bdir, f"{SHARE_ROOT}/results"]), timeout=20)
    stdin.close()
    out.channel.recv_exit_status()

    sftp = ctrl.open_sftp()
    sizes = {}
    try:
        for bname, bp in to_upload:
            rpath = f"{remote_bdir}/{bname}"
            need = True
            try:
                if bname != bundle_name and sftp.stat(rpath).st_size == bp.stat().st_size:
                    need = False
            except OSError:
                pass
            if need:
                sftp.put(str(bp), rpath)
            sizes[bname] = bp.stat().st_size
        with sftp.open(ENV_FILE, "w") as f:
            f.write(WORKER_ENV_SH)
    finally:
        sftp.close()
    return sizes


PREPARE_CTRL_PY = r"""
import concurrent.futures, json, pathlib, re, shlex, subprocess, sys, time

hosts = json.loads(sys.argv[1])
share_root = sys.argv[2]
bundle_name = sys.argv[3]
revisions = json.loads(sys.argv[4])
env_file = sys.argv[5]
py_bin = sys.argv[6]
cname = sys.argv[7]
master = hosts[0]

def host_cmd(host, argv):
    if host == master:
        return argv
    return ['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=8', 'root@' + host, shlex.join(argv)]

def ctr_cmd(host, argv):
    return host_cmd(host, ['docker', 'exec', '-i', cname, *argv])

def run_ok(argv, timeout=600, retries=2):
    last_err = None
    for attempt in range(retries + 1):
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        if p.returncode == 0:
            return p.stdout
        tail = ((p.stdout or '') + '\n' + (p.stderr or '')).splitlines()[-12:]
        last_err = f'rc={p.returncode}:' + ' | '.join(l[:140] for l in tail)
        if attempt < retries and p.returncode == 255:
            time.sleep(2)
            continue
        break
    raise RuntimeError(last_err)

prepared = []
for variant, rev in revisions.items():
    t0 = time.monotonic()
    unpack_sh = f'''set -euo pipefail
mkdir -p {shlex.quote(share_root)}/src
if [[ ! -d {shlex.quote(share_root)}/repo/.git ]]; then
    git clone --no-checkout {shlex.quote(share_root)}/bundles/{shlex.quote(bundle_name)} {shlex.quote(share_root)}/repo
else
    git -C {shlex.quote(share_root)}/repo fetch {shlex.quote(share_root)}/bundles/{shlex.quote(bundle_name)} '+refs/heads/*:refs/heads/*'
fi
wt={shlex.quote(share_root)}/src/{shlex.quote(variant)}
if [[ ! -e "$wt/.git" ]]; then
    git -C {shlex.quote(share_root)}/repo worktree add --detach "$wt" {shlex.quote(rev)}
else
    git -C "$wt" checkout --detach -f {shlex.quote(rev)}
fi
test "$(git -C "$wt" rev-parse HEAD)" = {shlex.quote(rev)}
for pair in "third-party/deep-jit:deep-jit.bundle" "third-party/magic_enum:magic_enum.bundle"; do
    sub="${{pair%%:*}}"
    bn="${{pair##*:}}"
    if [[ ! -e "$wt/$sub/.git" ]]; then
        rm -rf "$wt/$sub"
        mkdir -p "$(dirname "$wt/$sub")"
        git clone {shlex.quote(share_root)}/bundles/"$bn" "$wt/$sub"
    fi
done
source {shlex.quote(env_file)}
cache="$wt/.megamoe-runs/code"
timeout -k 10 540 bash "$wt/scripts/package_megamoe_run.sh" "$wt" {shlex.quote(rev)} {shlex.quote(py_bin)} "$cache"
'''
    out = run_ok(ctr_cmd(master, ['bash', '-c', unpack_sh]), timeout=600)
    snap = out.strip().splitlines()[-1]
    if not re.search(rev + r'-[0-9a-f]{64}$', snap):
        raise RuntimeError(f'bad_snap:{snap[:120]}')

    # /mnt/share is shared across all 8 nodes; verify import on all 8 nodes
    q_snap = shlex.quote(snap)
    def verify_one(host):
        chk = (
            f'source {shlex.quote(env_file)} && cd {q_snap} && '
            'export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}" && '
            + shlex.join(['timeout', '60', py_bin, '-c',
                          'import pathlib, deep_gemm; '
                          'assert pathlib.Path(deep_gemm._C.__file__).resolve().parent == pathlib.Path.cwd() / "deep_gemm"'])
        )
        try:
            run_ok(ctr_cmd(host, ['bash', '-c', chk]), timeout=90)
        except Exception as exc:
            raise RuntimeError(f'{host}:{exc}') from exc
        return host, 'ok'

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        node_ok = dict(pool.map(verify_one, hosts))
    prepared.append({'variant': variant, 'commit': rev, 'snapshot': pathlib.Path(snap).name, 'nodes_ok': len(node_ok), 'elapsed_s': round(time.monotonic() - t0, 2)})

print(json.dumps({'status': 'PASS', 'npu_work_started': False, 'prepared': prepared}, ensure_ascii=False))
"""


RUN_CTRL_PY = r"""
import concurrent.futures, csv, importlib.util, json, os, pathlib, re, shlex, subprocess, sys, time
from types import SimpleNamespace

hosts = json.loads(sys.argv[1])
master_data_ip = sys.argv[2]
variant = sys.argv[3]
revision = sys.argv[4]
timer_mode = int(sys.argv[5])
bs_list = json.loads(sys.argv[6])
combine_policy = sys.argv[7]
routing = sys.argv[8]
run_tag = sys.argv[9]
timeout_s = int(sys.argv[10])
port = int(sys.argv[11])
share_root = sys.argv[12]
env_file = sys.argv[13]
py_bin = sys.argv[14]
cname = sys.argv[15]
extra_env = json.loads(sys.argv[16]) if len(sys.argv) > 16 and sys.argv[16] else {}

master = hosts[0]
repo = pathlib.Path(share_root) / 'src' / variant
out_parent = pathlib.Path(share_root) / 'results' / run_tag
out_parent.mkdir(parents=True, exist_ok=True)
launcher_dir = out_parent / 'launcher'
(launcher_dir / 'scripts').mkdir(parents=True, exist_ok=True)
(launcher_dir / 'tests').mkdir(parents=True, exist_ok=True)

def host_cmd(host, argv):
    if host == master:
        return argv
    return ['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=8', 'root@' + host, shlex.join(argv)]

def ctr_cmd(host, argv):
    return host_cmd(host, ['docker', 'exec', '-i', cname, *argv])

def shell(host, command, *, local):
    patched = command.replace(f'MASTER_ADDR={master}', f'MASTER_ADDR={master_data_ip}')
    if extra_env:
        exports = ' && '.join(f'export {k}={shlex.quote(str(v))}' for k, v in extra_env.items())
        if f'source {env_file}' in patched:
            patched = patched.replace(f'source {env_file}', f'source {env_file} && {exports}', 1)
        else:
            patched = f'{exports} && {patched}'
    return ctr_cmd(master if local else host, ['bash', '-c', patched])

def check_occ(host):
    chk = (
        'for d in 0 1 2 3 4 5 6 7; do '
        's=$(LC_ALL=C timeout 6 npu-smi info -t proc-mem -i "$d" 2>/dev/null) || { echo unk; continue; }; '
        'if grep -qi "Process id" <<< "$s"; then echo busy; '
        'elif grep -Fq "No process in device." <<< "$s"; then echo idle; else echo unk; fi; done'
    )
    p = subprocess.run(host_cmd(host, ['bash', '-c', chk]), capture_output=True, text=True, timeout=60)
    lines = [l.strip() for l in p.stdout.splitlines() if l.strip()]
    busy = [i for i, st in enumerate(lines) if st != 'idle']
    if p.returncode != 0 or len(lines) != 8:
        busy = list(range(8))
    return host, busy

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    occ = dict(pool.map(check_occ, hosts))
if any(occ.values()):
    print(json.dumps({'status': 'BUSY', 'npu_work_started': False, 'busy': {k: v for k, v in occ.items() if v}}, ensure_ascii=False))
    sys.exit(0)

# Copy launcher script from repo (already on /mnt/share)
for rel in ('scripts/run_megamoe_ep64.py', 'tests/ep64-clock-align.default'):
    src_f = repo / rel
    if src_f.is_file():
        (launcher_dir / rel).write_bytes(src_f.read_bytes())

spec = importlib.util.spec_from_file_location('run_megamoe_ep64_9499', launcher_dir / 'scripts/run_megamoe_ep64.py')
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)

def prepare(args, output):
    pkg_log = output / 'package.log'
    cmd = f'source {shlex.quote(env_file)} && bash {shlex.quote(str(repo / "scripts/package_megamoe_run.sh"))} {shlex.quote(str(repo))} {shlex.quote(revision)} {shlex.quote(py_bin)}'
    p = subprocess.run(ctr_cmd(master, ['bash', '-c', cmd]), capture_output=True, text=True, timeout=600)
    pkg_log.write_text((p.stdout or '') + (p.stderr or ''))
    if p.returncode != 0:
        raise RuntimeError(f'package_failed:{p.returncode}')
    lines = [l.strip() for l in p.stdout.splitlines() if l.strip()]
    snap = pathlib.Path(lines[-1])
    if not re.search(revision + r'-[0-9a-f]{64}$', snap.name):
        raise RuntimeError(f'bad_snap:{snap.name[:80]}')
    (output / 'code_sync.json').write_text(json.dumps({'commit': revision, 'snapshot': snap.name, 'shared': True}, indent=2) + '\n')
    return snap

def launcher_run(argv, **kwargs):
    # /mnt/share is shared across all 8 nodes; scp from peer to same path is already in place!
    if argv and argv[0] == 'scp':
        return SimpleNamespace(returncode=0)
    return subprocess.run(argv, **kwargs)

launcher.subprocess = SimpleNamespace(Popen=subprocess.Popen, STDOUT=subprocess.STDOUT, TimeoutExpired=subprocess.TimeoutExpired, run=launcher_run)
launcher.shell = shell
launcher.prepare_code = prepare
os.environ.pop('MEGAMOE_EP64_RESTRICTED_SSH', None)
os.chdir(out_parent)

t0 = time.monotonic()
err_msg = None
try:
    sys.argv = [
        str(launcher_dir / 'scripts/run_megamoe_ep64.py'), '--hosts', *hosts, '--repo', str(repo),
        '--env-file', env_file, '--python', py_bin, '--timer', str(timer_mode),
        '--LL', '1', '--bs', *[str(b) for b in bs_list],
        '--combine-policy', combine_policy, '--routing', routing, '--clock-align', '1',
        '--clock-align-lead-us', '200000', '--port', str(port), '--timeout', str(max(300, timeout_s - 60)),
    ]
    launcher.main()
    rc = 0
except BaseException as exc:
    rc = 1
    err_msg = f'{type(exc).__name__}:{str(exc)[:220]}'
elapsed = round(time.monotonic() - t0, 2)

out_dirs = sorted(out_parent.glob(f'megamoe_ep*_timer{timer_mode}_*'))
out_dir = out_dirs[-1] if out_dirs else None
rep = {'status': 'PASS' if rc == 0 else 'FAIL', 'rc': rc, 'variant': variant, 'commit': revision,
       'timer': timer_mode, 'bs': bs_list, 'elapsed_s': elapsed, 'output_dir': str(out_dir) if out_dir else None}
if err_msg:
    rep['err'] = err_msg

if out_dir and out_dir.is_dir():
    pct_f = out_dir / 'rank_max_percentiles.csv'
    if pct_f.is_file():
        with pct_f.open() as f:
            rows = list(csv.DictReader(f))
        for idx, row in enumerate(rows, 1):
            bs = int(row['tokens_per_rank'])
            maxima, ok = None, 0
            for rk in range(len(hosts) * 8):
                cp = out_dir / f'node{rk // 8:02d}' / f'case{idx:03d}_bs{bs}_shared1' / f'rank{rk:04d}_msprof.csv'
                if cp.is_file():
                    with cp.open(newline='') as cf:
                        durs = [float(r['duration_us']) for r in csv.DictReader(cf)]
                    if len(durs) == 30:
                        ok += 1
                        maxima = durs if maxima is None else [max(a, b) for a, b in zip(maxima, durs)]
            if maxima and ok == len(hosts) * 8:
                row['mean_us'] = f'{sum(maxima)/len(maxima):.3f}'
                row['verified_ranks'] = ok
        rep['rank_max_percentiles'] = rows

    tsum_f = out_dir / 'timer_summary.json'
    if tsum_f.is_file():
        tsum = json.loads(tsum_f.read_text(encoding='utf-8'))
        by_case = {}
        for row in tsum:
            tok = str(row.get('tokens_per_rank', ''))
            rk = int(row.get('rank', -1))
            ku = row.get('kernel_us')
            if tok and ku is not None:
                by_case.setdefault(tok, []).append((float(ku), rk))
        ck, cs = {}, {}
        for tok, vals in sorted(by_case.items(), key=lambda kv: int(kv[0])):
            vals.sort()
            s_us, s_rk = vals[-1]
            ck[tok] = {'ranks': len(vals), 'min': round(vals[0][0], 2), 'p50': round(vals[len(vals)//2][0], 2), 'max': round(s_us, 2), 'slowest_rank': s_rk}
            bs_i = int(tok)
            cidx = (bs_list.index(bs_i) + 1) if bs_i in bs_list else 1
            tdir = out_dir / f'node{s_rk // 8:02d}' / f'case{cidx:03d}_bs{bs_i}_shared1'
            tcsv, tjson = tdir / f'rank{s_rk:04d}_timer.csv', tdir / f'rank{s_rk:04d}_timer.json'
            if tcsv.is_file() and tjson.is_file():
                meta = json.loads(tjson.read_text(encoding='utf-8')).get('metadata', {})
                cpus = float(meta.get('cycles_per_us', 50.0))
                ca = meta.get('clock_alignment') or {}
                off, orig = float(ca.get('offset_cycles', 0.0)), float(meta.get('origin_cycle', 0.0))
                fb, fcs = {}, {}
                with tcsv.open(newline='') as cf:
                    for r in csv.DictReader(cf):
                        fam = r['family']
                        sc = (float(r['start_cycle']) + off - orig) / cpus
                        ec = (float(r['end_cycle']) + off - orig) / cpus
                        if fam not in fb:
                            fb[fam] = [sc, ec]
                        else:
                            fb[fam][0] = min(fb[fam][0], sc)
                            fb[fam][1] = max(fb[fam][1], ec)
                        k = (fam, r['core'], r['lane'])
                        fcs[k] = fcs.get(k, 0.0) + max(0.0, ec - sc)
                cs[tok] = {'rank': s_rk, 'families': {f: {'s': round(st, 2), 'e': round(en, 2), 'sp': round(en - st, 2),
                           'mx': round(max((v for (f2, _, _), v in fcs.items() if f2 == f), default=0.0), 2)} for f, (st, en) in sorted(fb.items())}}
        rep['timer_kernel_us_by_case'] = ck
        rep['timer_stage_breakdown'] = cs

    if rc != 0:
        tails = {}
        for lf in ('node00.log', 'node01.log', 'node02.log', 'package.log'):
            p = out_dir / lf
            if p.is_file():
                ls = p.read_text(errors='replace').splitlines()
                tails[lf] = [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:200] for l in ls[-35:] if l.strip()]
        rep['worker_tails'] = tails

print(json.dumps(rep, ensure_ascii=False))
"""


VERIFY_CTRL_PY = r"""
import concurrent.futures, json, pathlib, re, shlex, subprocess, sys, time

hosts = json.loads(sys.argv[1])
master_data_ip = sys.argv[2]
bs_list = json.loads(sys.argv[3])
num_runs = int(sys.argv[4])
port_base = int(sys.argv[5])
hccl_base = int(sys.argv[6])
cand_var = sys.argv[7]
cand_rev = sys.argv[8]
base_rev = sys.argv[9]
share_root = sys.argv[10]
env_file = sys.argv[11]
py_bin = sys.argv[12]
cname = sys.argv[13]
extra_env = json.loads(sys.argv[14]) if len(sys.argv) > 14 and sys.argv[14] else {}
master = hosts[0]

def host_cmd(host, argv):
    if host == master:
        return argv
    return ['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=8', 'root@' + host, shlex.join(argv)]

def ctr_cmd(host, argv):
    return host_cmd(host, ['docker', 'exec', '-i', cname, *argv])

def find_snap(variant, rev):
    cdir = pathlib.Path(share_root) / 'src' / variant / '.megamoe-runs' / 'code'
    cands = sorted(cdir.glob(f'{rev}-*'))
    cands = [p for p in cands if p.is_dir()]
    if not cands:
        raise RuntimeError(f'missing_snap:{variant}:{rev}')
    return str(cands[-1])

worker_py = r'''
import hashlib, json, os, pathlib, sys
import torch, torch.distributed as dist, torch_npu
sys.path.insert(0, str(pathlib.Path(os.environ['SNAP_DIR']) / 'tests'))
import deep_gemm
from deep_gemm.mega.pod_union_policy import select_pod_union_flash_policy
from test_mega_moe import MegaMoECase, init_dist

def worker(local_rank, args):
    bs_list, num_runs, out_dir = args
    rank, world, group = init_dist(local_rank, 8)
    H, I, E, topk, shared = 5120, 2304, 384, 6, 1
    policies = {bs: select_pod_union_flash_policy(bs, ep=world, local_ranks=8, hidden=H, intermediate_hidden=I,
                                                  experts=E, topk=topk, shared=shared, low_latency=True)
                for bs in bs_list}
    hosts = [r // 8 for r in range(world)]
    out_p = pathlib.Path(out_dir)
    out_p.mkdir(parents=True, exist_ok=True)
    res = {}
    for sync_key in (None, 'v5'):
        group_bs = [bs for bs in bs_list if policies[bs].union_sync == sync_key]
        if not group_bs:
            continue
        cap = max(group_bs)
        base = deep_gemm.SymmBuffer(group, E, cap, topk, H, I, shared,
                                    union_sync=sync_key, union_port_ids=hosts if sync_key else None)
        if any(policies[bs].combine_urma for bs in group_bs):
            base.prepare_combine_urma(hosts)
        for bs in group_bs:
            pol = policies[bs]
            dist.barrier(group)
            case = MegaMoECase(group, H, I, E, topk, bs, shared, base=base,
                               activation_clamp=10.0, routing='balanced', low_latency=True,
                               with_baseline=False)
            case.combine_urma = pol.combine_urma
            torch.manual_seed(12345 + bs * 100 + rank)
            case.create_inputs(bs)
            x0, x0_sf = case.x.clone(), case.x_sf.clone()
            idx0, w0 = case.topk_idx.clone(), case.topk_weights.clone()
            torch.manual_seed(67890 + bs * 100 + rank)
            case.create_inputs(bs)
            x1, x1_sf = case.x.clone(), case.x_sf.clone()
            idx1, w1 = case.topk_idx.clone(), case.topk_weights.clone()
            epochs = []
            for it in range(num_runs):
                if it % 2 == 0:
                    case.x.copy_(x0); case.x_sf.copy_(x0_sf); case.topk_idx.copy_(idx0); case.topk_weights.copy_(w0)
                else:
                    case.x.copy_(x1); case.x_sf.copy_(x1_sf); case.topk_idx.copy_(idx1); case.topk_weights.copy_(w1)
                dist.barrier(group)
                case.run_fused(profile_timer=False)
                torch.npu.synchronize()
                y_u16 = case.y.view(torch.uint16).cpu().contiguous()
                y_f = case.y.float().cpu()
                raw = y_u16.numpy().tobytes()
                epochs.append({
                    'sha': hashlib.sha256(raw).hexdigest()[:16],
                    'nan': int(torch.isnan(y_f).sum().item()),
                    'inf': int(torch.isinf(y_f).sum().item()),
                    'sent': int((y_u16 == 0xffff).sum().item()),
                    'stats': int(case.recv_stats.cpu().sum().item()),
                })
            res[str(bs)] = epochs
            dist.barrier(group)
            case.destroy()
        base.destroy()
    (out_p / f'rank{rank:04d}.json').write_text(json.dumps(res))
    dist.barrier(group)
    dist.destroy_process_group()

if __name__ == '__main__':
    bs_list = json.loads(sys.argv[1])
    num_runs = int(sys.argv[2])
    out_dir = sys.argv[3]
    torch.multiprocessing.spawn(worker, args=((bs_list, num_runs, out_dir),), nprocs=8)
'''

def run_one(variant, rev, idx):
    snap = find_snap(variant, rev)
    run_dir = pathlib.Path(share_root) / 'results' / f'verify_{variant}_{int(time.time())}'
    run_dir.mkdir(parents=True, exist_ok=True)
    wfile = run_dir / 'verify_worker.py'
    wfile.write_text(worker_py)
    port = port_base + 2 * idx
    hccl = hccl_base + 1000 * idx
    extra_exp = ''.join(f' export {k}={shlex.quote(str(v))};' for k, v in extra_env.items()) if variant != 'base' else ''
    def launch_node(ni):
        host = hosts[ni]
        cmd = (f'source {shlex.quote(env_file)} && export MASTER_ADDR={master_data_ip} MASTER_PORT={port} '
               f'HCCL_IF_BASE_PORT={hccl} WORLD_SIZE=8 RANK={ni} SNAP_DIR={shlex.quote(snap)} '
               f'PYTHONPATH={shlex.quote(snap)}${{PYTHONPATH:+:$PYTHONPATH}};{extra_exp} '
               f'{shlex.quote(py_bin)} {shlex.quote(str(wfile))} {shlex.quote(json.dumps(bs_list))} {num_runs} {shlex.quote(str(run_dir))}')
        p = subprocess.run(ctr_cmd(host, ['bash', '-c', cmd]), capture_output=True, text=True, timeout=600)
        return host, p.returncode, (p.stderr or p.stdout).splitlines()[-15:]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        res = list(pool.map(launch_node, range(len(hosts))))
    bad = {h: tail for h, rc, tail in res if rc != 0}
    if bad:
        return None, {'status': 'FAIL', 'variant': variant, 'errs': bad}
    data = {}
    for rk in range(len(hosts) * 8):
        rf = run_dir / f'rank{rk:04d}.json'
        if not rf.is_file():
            return None, {'status': 'FAIL', 'variant': variant, 'missing_rank': rk}
        data[rk] = json.loads(rf.read_text())
    return data, None

base_data, err = run_one('base', base_rev, 0)
if err:
    print(json.dumps(err, ensure_ascii=False))
    sys.exit(0)
time.sleep(5)
cand_data, err = run_one(cand_var, cand_rev, 1)
if err:
    print(json.dumps(err, ensure_ascii=False))
    sys.exit(0)

summary = {}
all_exact = True
for bs in bs_list:
    k = str(bs)
    tot = exact = nan_b = inf_b = sent_b = stats_b = 0
    mismatches = []
    for rk in range(len(hosts) * 8):
        for ep, (b, c) in enumerate(zip(base_data[rk][k], cand_data[rk][k])):
            tot += 1
            if c['nan']: nan_b += 1
            if c['inf']: inf_b += 1
            if c['sent']: sent_b += 1
            if c['stats'] != b['stats']: stats_b += 1
            if c['sha'] == b['sha'] and c['stats'] == b['stats']:
                exact += 1
            else:
                all_exact = False
                if len(mismatches) < 5:
                    mismatches.append({'rank': rk, 'epoch': ep, 'base': b['sha'], 'cand': c['sha'], 'sent': c['sent']})
    summary[k] = {'total': tot, 'bit_exact': exact, 'nan_bad': nan_b, 'inf_bad': inf_b, 'sent_bad': sent_b, 'stats_bad': stats_b, 'mismatches': mismatches}

print(json.dumps({'status': 'PASS' if all_exact else 'FAIL', 'bit_exact_all': all_exact, 'summary': summary}, ensure_ascii=False))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    action = options["action"]

    logging.disable(logging.CRITICAL)
    user, entries = parse_9499_hosts()
    hosts = [h for h, _ in entries]
    ctrl_host, ctrl_pw = entries[0]

    if action == "stage_and_prepare":
        repo_url = options.get("repo_url", "https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git")
        upstream_url = options.get("upstream_url", "https://github.com/baimangmang3/DeepGEMM-Ascend-public.git")
        revisions = options["revisions"]
        bundle_name = options.get("bundle_name", "main-v10.bundle")
        with ssh_connect_host(ctrl_host, user, ctrl_pw, attempts=3) as ctrl:
            sizes = {} if options.get("skip_upload") else build_and_upload_bundles(ctrl, repo_url, upstream_url, revisions, bundle_name)
            cmd = shlex.join([
                "python3", "-c", PREPARE_CTRL_PY,
                json.dumps(hosts), SHARE_ROOT, bundle_name, json.dumps(revisions),
                ENV_FILE, PYTHON_BIN, CONTAINER_NAME,
            ])
            stdin, out, err = ctrl.exec_command(cmd, timeout=900)
            stdin.close()
            raw = out.read(32000).decode("utf-8", "replace").strip()
            rc = out.channel.recv_exit_status()
            if rc != 0 or not raw:
                et = err.read(2048).decode("utf-8", "replace").strip()
                print(json.dumps({"status": "FAIL", "rc": rc, "out": raw[-500:], "err": et[-500:]}, ensure_ascii=False))
                return 0
            res = json.loads(raw.splitlines()[-1])
            res["bundle_sizes"] = sizes
            print(re.sub(r"[<>|&$`]", " ", json.dumps(res, ensure_ascii=False))[:32000])
        return 0

    if action == "run_sequence":
        jobs = list(options["jobs"])
        with ssh_connect_host(ctrl_host, user, ctrl_pw, attempts=3) as ctrl:
            results = []
            for jidx, job in enumerate(jobs):
                if jidx > 0:
                    time.sleep(5)
                cmd = shlex.join([
                    "python3", "-c", RUN_CTRL_PY,
                    json.dumps(hosts), MASTER_DATA_IP, job["variant"], job["expected_commit"],
                    str(int(job.get("timer", 0))), json.dumps(list(job.get("bs", [32, 64, 128, 256, 512, 1024]))),
                    job.get("combine_policy", "auto"), job.get("routing", "balanced"),
                    job.get("run_tag", f"{job['variant']}-t{job.get('timer', 0)}"),
                    str(int(job.get("timeout_s", 900))), str(int(job.get("port", 28501 + 2 * jidx))),
                    SHARE_ROOT, ENV_FILE, PYTHON_BIN, CONTAINER_NAME,
                    json.dumps(job.get("extra_env") or {}),
                ])
                stdin, out, err = ctrl.exec_command(cmd, timeout=int(job.get("timeout_s", 900)) + 180)
                stdin.close()
                raw = out.read(65536).decode("utf-8", "replace").strip()
                rc = out.channel.recv_exit_status()
                if raw:
                    last = raw.splitlines()[-1].strip()
                    try:
                        parsed = json.loads(last)
                    except Exception:
                        parsed = {"status": "FAIL", "rc": rc, "raw_tail": last[-500:]}
                else:
                    et = err.read(2048).decode("utf-8", "replace").strip()
                    parsed = {"status": "FAIL", "rc": rc, "err": et[-500:]}
                results.append(parsed)
                if not isinstance(parsed, dict) or parsed.get("status") != "PASS":
                    break
            overall = "PASS" if (len(results) == len(jobs) and all(isinstance(r, dict) and r.get("status") == "PASS" for r in results)) else "PARTIAL"
            payload = json.dumps({"status": overall, "results": results}, ensure_ascii=False)
            print(re.sub(r"[<>|&$`]", " ", payload)[:32000])
        return 0

    if action == "verify_vs_base":
        bs_list = list(options.get("bs", [32, 64, 128, 256, 512, 1024]))
        num_runs = int(options.get("num_runs", 10))
        port_base = int(options.get("port", 28551))
        hccl_base = int(options.get("hccl_base_port", 60932))
        cand_var = options.get("variant", "v10")
        cand_rev = options["expected_commit"]
        base_rev = options.get("base_commit", "c69b0dae5f113b6dceb33c0649cac13241c26c5d")
        extra_env = options.get("extra_env") or {}
        with ssh_connect_host(ctrl_host, user, ctrl_pw, attempts=3) as ctrl:
            cmd = shlex.join([
                "python3", "-c", VERIFY_CTRL_PY,
                json.dumps(hosts), MASTER_DATA_IP, json.dumps(bs_list), str(num_runs),
                str(port_base), str(hccl_base), cand_var, cand_rev, base_rev,
                SHARE_ROOT, ENV_FILE, PYTHON_BIN, CONTAINER_NAME, json.dumps(extra_env),
            ])
            stdin, out, err = ctrl.exec_command(cmd, timeout=1200)
            stdin.close()
            raw = out.read(32000).decode("utf-8", "replace").strip()
            rc = out.channel.recv_exit_status()
            if raw:
                print(re.sub(r"[<>|&$`]", " ", raw.splitlines()[-1])[:32000])
            else:
                et = err.read(2048).decode("utf-8", "replace").strip()
                print(json.dumps({"status": "FAIL", "rc": rc, "err": et[-500:]}, ensure_ascii=False))
        return 0

    raise ValueError(f"unsupported_action:{action}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "err": type(exc).__name__, "msg": re.sub(r"[<>|&$`'\"]", " ", str(exc))[:300]}))
        raise SystemExit(0)
