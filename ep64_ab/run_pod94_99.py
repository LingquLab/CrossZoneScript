#!/usr/bin/env python3
"""Direct-Paramiko multi-node stage, prepare, paired EP64 A/B + timer=1, and bit-exact verification on 141.61.94.99 Pod."""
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


def ssh_exec(host, user, password, argv, timeout=600):
    with ssh_connect_host(host, user, password, attempts=3) as client:
        cmd = argv if isinstance(argv, str) else shlex.join(argv)
        stdin, out, err = client.exec_command(cmd, timeout=timeout)
        stdin.close()
        stdout = out.read(65536).decode("utf-8", "replace")
        stderr = err.read(16384).decode("utf-8", "replace")
        rc = out.channel.recv_exit_status()
        return rc, stdout, stderr


def ctr_exec(host, user, password, bash_script, timeout=600):
    return ssh_exec(host, user, password, ["docker", "exec", "-i", CONTAINER_NAME, "bash", "-c", bash_script], timeout=timeout)


def run_local(cmd, cwd=None, timeout=240):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"local_cmd_failed:{cmd[:4]}:{p.returncode}:{(p.stderr or p.stdout)[-240:]}")
    return p.stdout


def build_and_upload_bundles(ctrl, repo_url, upstream_url, revisions, bundle_name):
    bdir = Path(tempfile.gettempdir()) / "megamoe-ep64-bundles"
    bdir.mkdir(parents=True, exist_ok=True)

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


def check_all_idle(entries, user):
    chk = (
        'for d in 0 1 2 3 4 5 6 7; do '
        'st=unk; '
        'for r in 1 2; do '
        's=$(LC_ALL=C timeout 12 npu-smi info -t proc-mem -i "$d" 2>/dev/null) || { sleep 1; continue; }; '
        'if grep -qi "Process id" <<< "$s"; then st=busy; break; '
        'elif grep -Fq "No process in device." <<< "$s"; then st=idle; break; fi; '
        'sleep 1; done; echo "$st"; done'
    )
    def one(item):
        host, pw = item
        rc, out, _ = ssh_exec(host, user, pw, ["bash", "-c", chk], timeout=90)
        lines = [l.strip() for l in out.splitlines() if l.strip()]
        busy = [f"{i}:{st}" for i, st in enumerate(lines) if st != "idle"]
        if rc != 0 or len(lines) != 8:
            busy = [f"rc={rc}:len={len(lines)}"]
        return host, busy
    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(pool.map(one, entries))


AGGREGATE_PY = r"""
import csv, json, math, pathlib, statistics, sys

out_dir = pathlib.Path(sys.argv[1])
timer_mode = int(sys.argv[2])
bs_list = json.loads(sys.argv[3])
num_hosts = int(sys.argv[4])
world = num_hosts * 8

rep = {}
if timer_mode == 0:
    def pct(vals, p):
        s = sorted(vals)
        if not s:
            return 0.0
        k = (len(s) - 1) * (p / 100.0)
        lo = math.floor(k)
        hi = math.ceil(k)
        return s[lo] if lo == hi else s[lo] + (s[hi] - s[lo]) * (k - lo)

    rows = []
    for idx, bs in enumerate(bs_list, 1):
        maxima, ok = None, 0
        for rk in range(world):
            cp = out_dir / f'node{rk // 8:02d}' / f'case{idx:03d}_bs{bs}_shared1' / f'rank{rk:04d}_msprof.csv'
            if cp.is_file():
                with cp.open(newline='') as cf:
                    durs = [float(r['duration_us']) for r in csv.DictReader(cf)]
                if len(durs) == 30:
                    ok += 1
                    maxima = durs if maxima is None else [max(a, b) for a, b in zip(maxima, durs)]
        if maxima:
            rows.append({
                'tokens_per_rank': str(bs),
                'ranks': str(ok),
                'iterations': str(len(maxima)),
                'p50_us': f'{pct(maxima, 50):.3f}',
                'p95_us': f'{pct(maxima, 95):.3f}',
                'p99_us': f'{pct(maxima, 99):.3f}',
                'mean_us': f'{sum(maxima)/len(maxima):.3f}',
                'verified_ranks': ok,
            })
    rep['rank_max_percentiles'] = rows
else:
    ck, cs = {}, {}
    for idx, bs in enumerate(bs_list, 1):
        vals = []
        for rk in range(world):
            tdir = out_dir / f'node{rk // 8:02d}' / f'case{idx:03d}_bs{bs}_shared1'
            tcsv, tjson = tdir / f'rank{rk:04d}_timer.csv', tdir / f'rank{rk:04d}_timer.json'
            if not (tcsv.is_file() and tjson.is_file()):
                continue
            meta = json.loads(tjson.read_text(encoding='utf-8')).get('metadata', {})
            cpus = float(meta.get('cycles_per_us', 50.0))
            ks, ke = None, None
            with tcsv.open(newline='') as cf:
                for r in csv.DictReader(cf):
                    if r['family'] == 'KERNEL_TIMING':
                        sc, ec = float(r['start_cycle']), float(r['end_cycle'])
                        ks = sc if ks is None else min(ks, sc)
                        ke = ec if ke is None else max(ke, ec)
            if ks is not None and ke is not None:
                vals.append(((ke - ks) / cpus, rk))
        if not vals:
            continue
        vals.sort()
        s_us, s_rk = vals[-1]
        ck[str(bs)] = {'ranks': len(vals), 'min': round(vals[0][0], 2), 'p50': round(vals[len(vals)//2][0], 2), 'max': round(s_us, 2), 'slowest_rank': s_rk}
        tdir = out_dir / f'node{s_rk // 8:02d}' / f'case{idx:03d}_bs{bs}_shared1'
        tcsv, tjson = tdir / f'rank{s_rk:04d}_timer.csv', tdir / f'rank{s_rk:04d}_timer.json'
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
        cs[str(bs)] = {'rank': s_rk, 'families': {f: {'s': round(st, 2), 'e': round(en, 2), 'sp': round(en - st, 2),
                       'mx': round(max((v for (f2, _, _), v in fcs.items() if f2 == f), default=0.0), 2)} for f, (st, en) in sorted(fb.items())}}
    rep['timer_kernel_us_by_case'] = ck
    rep['timer_stage_breakdown'] = cs

print(json.dumps(rep, ensure_ascii=False))
"""


VERIFY_WORKER_PY = r"""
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
"""


def find_snap_on_master(ctrl_host, user, ctrl_pw, variant, rev):
    cmd = f"ls -1d {shlex.quote(SHARE_ROOT)}/src/{shlex.quote(variant)}/.megamoe-runs/code/{shlex.quote(rev)}-* 2>/dev/null | grep -v '\\.tar\\.gz$' | tail -n 1"
    rc, out, err = ssh_exec(ctrl_host, user, ctrl_pw, ["bash", "-c", cmd], timeout=20)
    snap = out.strip()
    if rc != 0 or not snap:
        raise RuntimeError(f"missing_snap:{variant}:{rev}")
    return snap


def run_one_job(entries, user, job):
    ctrl_host, ctrl_pw = entries[0]
    variant = job["variant"]
    rev = job["expected_commit"]
    timer_mode = int(job.get("timer", 0))
    bs_list = list(job.get("bs", [32, 64, 128, 256, 512, 1024]))
    combine_policy = job.get("combine_policy", "auto")
    routing = job.get("routing", "balanced")
    run_tag = job.get("run_tag", f"{variant}-t{timer_mode}")
    timeout_s = int(job.get("timeout_s", 900))
    port = int(job.get("port", 28501))
    extra_env = job.get("extra_env") or {}

    occ = check_all_idle(entries, user)
    if any(occ.values()):
        return {"status": "BUSY", "npu_work_started": False, "busy": {k: v for k, v in occ.items() if v}}

    snap = find_snap_on_master(ctrl_host, user, ctrl_pw, variant, rev)
    ts = time.strftime("%m%d%H%M%S", time.gmtime())
    out_dir = f"{SHARE_ROOT}/results/{run_tag}/megamoe_ep64_timer{timer_mode}_{ts}"
    ssh_exec(ctrl_host, user, ctrl_pw, ["mkdir", "-p", out_dir], timeout=20)

    t0 = time.monotonic()
    def launch_node(item):
        ni, (host, pw) = item
        stage = f"{out_dir}/node{ni:02d}"
        logf = f"{out_dir}/node{ni:02d}.log"
        test = [
            PYTHON_BIN, "tests/test_mega_moe.py", "--num-processes", "8",
            "--hidden", "5120", "--intermediate-hidden", "2304", "--num-experts", "384",
            "--num-topk", "6", "--num-shared-experts", "1", "--activation-clamp", "10",
            "--routing", routing, "--low-latency", "1", "--skip-baseline",
            "--num-tokens", *[str(b) for b in bs_list],
            "--clock-align", "1", "--clock-align-lead-us", "200000",
        ]
        if combine_policy != "auto":
            test += ["--combine-policy", combine_policy]
        if timer_mode == 1:
            test += ["--skip-prof", "--timer-dir", stage]
        else:
            test += ["--samples-dir", stage]
        exports = [
            f"MASTER_ADDR={MASTER_DATA_IP}", f"MASTER_PORT={port}",
            f"WORLD_SIZE={len(entries)}", f"RANK={ni}", "EP_DISABLE_BARRIER_PROFILING=0",
        ] + [f"{k}={shlex.quote(str(v))}" for k, v in extra_env.items()]
        bash_cmd = (
            f"set -e; source {shlex.quote(ENV_FILE)}; "
            + " ".join(f"export {e};" for e in exports)
            + f" cd {shlex.quote(snap)}; export PYTHONPATH=\"$PWD${{PYTHONPATH:+:$PYTHONPATH}}\"; "
            + f"mkdir -p {shlex.quote(stage)}; "
            + f"timeout -k 20s {timeout_s}s {shlex.join(test)} > {shlex.quote(logf)} 2>&1"
        )
        rc, out, err = ctr_exec(host, user, pw, bash_cmd, timeout=timeout_s + 60)
        return ni, host, rc, logf

    with ThreadPoolExecutor(max_workers=len(entries)) as pool:
        node_res = list(pool.map(launch_node, enumerate(entries)))
    elapsed = round(time.monotonic() - t0, 2)

    failed = [(ni, h, rc, lf) for ni, h, rc, lf in node_res if rc != 0]
    rep = {
        "status": "PASS" if not failed else "FAIL",
        "rc": 0 if not failed else failed[0][2],
        "variant": variant, "commit": rev, "timer": timer_mode,
        "bs": bs_list, "elapsed_s": elapsed, "output_dir": out_dir,
    }
    if failed:
        tails = {}
        for ni, h, rc, lf in failed[:3]:
            _, tout, _ = ssh_exec(ctrl_host, user, ctrl_pw, ["tail", "-n", "35", lf], timeout=20)
            tails[f"node{ni:02d}({h},rc={rc})"] = [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:200] for l in tout.splitlines() if l.strip()]
        rep["worker_tails"] = tails
        return rep

    rc, aout, aerr = ssh_exec(
        ctrl_host, user, ctrl_pw,
        ["python3", "-c", AGGREGATE_PY, out_dir, str(timer_mode), json.dumps(bs_list), str(len(entries))],
        timeout=90,
    )
    if rc == 0 and aout.strip().startswith("{"):
        rep.update(json.loads(aout.strip().splitlines()[-1]))
    else:
        rep["agg_err"] = (aerr or aout)[-300:]
    return rep


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    action = options["action"]

    logging.disable(logging.CRITICAL)
    user, entries = parse_9499_hosts()
    ctrl_host, ctrl_pw = entries[0]

    if action == "status":
        cmd = (
            f"ls -lt {shlex.quote(SHARE_ROOT)}/results/ 2>/dev/null | head -n 12; "
            f"echo '---LATEST---'; "
            f"lf=$(find {shlex.quote(SHARE_ROOT)}/results -name 'node00.log' -printf '%T@ %p\\n' 2>/dev/null | sort -nr | head -n 1 | awk '{{print $2}}'); "
            f"echo \"LOG:$lf\"; "
            f"if [ -n \"$lf\" ]; then tail -n 20 \"$lf\"; fi"
        )
        rc, out, err = ssh_exec(ctrl_host, user, ctrl_pw, ["bash", "-c", cmd], timeout=25)
        lines = [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:180] for l in (out + "\n" + err).splitlines() if l.strip()]
        print(json.dumps({"status": "PASS", "npu_work_started": False, "lines": lines[-35:]}, ensure_ascii=False))
        return 0

    if action == "stage_and_prepare":
        repo_url = options.get("repo_url", "https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git")
        upstream_url = options.get("upstream_url", "https://github.com/baimangmang3/DeepGEMM-Ascend-public.git")
        revisions = options["revisions"]
        bundle_name = options.get("bundle_name", "main-base-v10.bundle")
        sizes = {}
        if not options.get("skip_upload"):
            with ssh_connect_host(ctrl_host, user, ctrl_pw, attempts=3) as ctrl:
                sizes = build_and_upload_bundles(ctrl, repo_url, upstream_url, revisions, bundle_name)
        else:
            with ssh_connect_host(ctrl_host, user, ctrl_pw, attempts=3) as ctrl:
                sftp = ctrl.open_sftp()
                try:
                    with sftp.open(ENV_FILE, "w") as f:
                        f.write(WORKER_ENV_SH)
                finally:
                    sftp.close()

        prepared = []
        for variant, rev in revisions.items():
            t0 = time.monotonic()
            build_sh = f'''set -euo pipefail
mkdir -p {shlex.quote(SHARE_ROOT)}/src
if [[ ! -d {shlex.quote(SHARE_ROOT)}/repo/.git ]]; then
    git clone --no-checkout {shlex.quote(SHARE_ROOT)}/bundles/{shlex.quote(bundle_name)} {shlex.quote(SHARE_ROOT)}/repo
else
    git -C {shlex.quote(SHARE_ROOT)}/repo fetch {shlex.quote(SHARE_ROOT)}/bundles/{shlex.quote(bundle_name)} '+refs/heads/*:refs/heads/*'
fi
wt={shlex.quote(SHARE_ROOT)}/src/{shlex.quote(variant)}
if [[ ! -e "$wt/.git" ]]; then
    git -C {shlex.quote(SHARE_ROOT)}/repo worktree add --detach "$wt" {shlex.quote(rev)}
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
        git clone {shlex.quote(SHARE_ROOT)}/bundles/"$bn" "$wt/$sub"
    fi
done
source {shlex.quote(ENV_FILE)}
cache="$wt/.megamoe-runs/code"
timeout -k 10 540 bash "$wt/scripts/package_megamoe_run.sh" "$wt" {shlex.quote(rev)} {shlex.quote(PYTHON_BIN)} "$cache"
'''
            rc, out, err = ctr_exec(ctrl_host, user, ctrl_pw, build_sh, timeout=600)
            if rc != 0:
                print(json.dumps({"status": "FAIL", "stage": "build", "variant": variant, "rc": rc, "tail": (out + "\n" + err)[-500:]}, ensure_ascii=False))
                return 0
            snap = out.strip().splitlines()[-1]
            if not re.search(rev + r"-[0-9a-f]{64}$", snap):
                print(json.dumps({"status": "FAIL", "stage": "bad_snap", "variant": variant, "snap": snap[:120]}, ensure_ascii=False))
                return 0

            def verify_node(item):
                host, pw = item
                chk = (
                    f"source {shlex.quote(ENV_FILE)} && cd {shlex.quote(snap)} && "
                    'export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}" && '
                    + shlex.join(["timeout", "60", PYTHON_BIN, "-c",
                                  'import pathlib, deep_gemm; '
                                  'assert pathlib.Path(deep_gemm._C.__file__).resolve().parent == pathlib.Path.cwd() / "deep_gemm"'])
                )
                vrc, vout, verr = ctr_exec(host, user, pw, chk, timeout=90)
                return host, vrc, (vout + "\n" + verr)[-200:]

            with ThreadPoolExecutor(max_workers=len(entries)) as pool:
                vres = list(pool.map(verify_node, entries))
            bad = {h: f"rc={r}:{t}" for h, r, t in vres if r != 0}
            if bad:
                print(json.dumps({"status": "FAIL", "stage": "verify_import", "variant": variant, "bad": bad}, ensure_ascii=False))
                return 0
            prepared.append({"variant": variant, "commit": rev, "snapshot": Path(snap).name, "nodes_ok": len(vres), "elapsed_s": round(time.monotonic() - t0, 2)})

        print(re.sub(r"[<>|&$`]", " ", json.dumps({"status": "PASS", "npu_work_started": False, "bundle_sizes": sizes, "prepared": prepared}, ensure_ascii=False))[:32000])
        return 0

    if action == "run_sequence":
        jobs = list(options["jobs"])
        results = []
        for jidx, job in enumerate(jobs):
            if jidx > 0:
                time.sleep(5)
            res = run_one_job(entries, user, job)
            results.append(res)
            if res.get("status") != "PASS":
                break
        overall = "PASS" if (len(results) == len(jobs) and all(r.get("status") == "PASS" for r in results)) else "PARTIAL"
        print(re.sub(r"[<>|&$`]", " ", json.dumps({"status": overall, "results": results}, ensure_ascii=False))[:32000])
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

        occ = check_all_idle(entries, user)
        if any(occ.values()):
            print(json.dumps({"status": "BUSY", "npu_work_started": False, "busy": {k: v for k, v in occ.items() if v}}, ensure_ascii=False))
            return 0

        def run_variant(variant, rev, idx):
            snap = find_snap_on_master(ctrl_host, user, ctrl_pw, variant, rev)
            run_dir = f"{SHARE_ROOT}/results/verify_{variant}_{int(time.time())}"
            wfile = f"{run_dir}/verify_worker.py"
            ssh_exec(ctrl_host, user, ctrl_pw, ["mkdir", "-p", run_dir], timeout=20)
            with ssh_connect_host(ctrl_host, user, ctrl_pw, attempts=3) as ctrl:
                sftp = ctrl.open_sftp()
                try:
                    with sftp.open(wfile, "w") as f:
                        f.write(VERIFY_WORKER_PY)
                finally:
                    sftp.close()
            port = port_base + 2 * idx
            hccl = hccl_base + 1000 * idx
            extra_exp = "".join(f" export {k}={shlex.quote(str(v))};" for k, v in extra_env.items()) if variant != "base" else ""
            def one(item):
                ni, (host, pw) = item
                cmd = (
                    f"source {shlex.quote(ENV_FILE)} && export MASTER_ADDR={MASTER_DATA_IP} MASTER_PORT={port} "
                    f"HCCL_IF_BASE_PORT={hccl} WORLD_SIZE={len(entries)} RANK={ni} SNAP_DIR={shlex.quote(snap)} "
                    f'PYTHONPATH={shlex.quote(snap)}${{PYTHONPATH:+:$PYTHONPATH}};{extra_exp} '
                    f"{shlex.quote(PYTHON_BIN)} {shlex.quote(wfile)} {shlex.quote(json.dumps(bs_list))} {num_runs} {shlex.quote(run_dir)}"
                )
                rc, out, err = ctr_exec(host, user, pw, cmd, timeout=600)
                return host, rc, (err or out).splitlines()[-15:]
            with ThreadPoolExecutor(max_workers=len(entries)) as pool:
                res = list(pool.map(one, enumerate(entries)))
            bad = {h: t for h, r, t in res if r != 0}
            if bad:
                return None, {"status": "FAIL", "variant": variant, "errs": bad}
            return run_dir, None

        base_dir, err = run_variant("base", base_rev, 0)
        if err:
            print(re.sub(r"[<>|&$`]", " ", json.dumps(err, ensure_ascii=False))[:32000])
            return 0
        time.sleep(5)
        cand_dir, err = run_variant(cand_var, cand_rev, 1)
        if err:
            print(re.sub(r"[<>|&$`]", " ", json.dumps(err, ensure_ascii=False))[:32000])
            return 0

        cmp_py = (
            "import json, pathlib, sys\n"
            "bdir, cdir, bs_list, world = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), json.loads(sys.argv[3]), int(sys.argv[4])\n"
            "summary, all_exact = {}, True\n"
            "for bs in bs_list:\n"
            "    k = str(bs); tot = exact = nan_b = inf_b = sent_b = stats_b = 0; mm = []\n"
            "    for rk in range(world):\n"
            "        bd = json.loads((bdir / f'rank{rk:04d}.json').read_text())[k]\n"
            "        cd = json.loads((cdir / f'rank{rk:04d}.json').read_text())[k]\n"
            "        for ep, (b, c) in enumerate(zip(bd, cd)):\n"
            "            tot += 1\n"
            "            if c['nan']: nan_b += 1\n"
            "            if c['inf']: inf_b += 1\n"
            "            if c['sent']: sent_b += 1\n"
            "            if c['stats'] != b['stats']: stats_b += 1\n"
            "            if c['sha'] == b['sha'] and c['stats'] == b['stats']: exact += 1\n"
            "            else:\n"
            "                all_exact = False\n"
            "                if len(mm) < 5: mm.append({'rank': rk, 'epoch': ep, 'base': b['sha'], 'cand': c['sha'], 'sent': c['sent']})\n"
            "    summary[k] = {'total': tot, 'bit_exact': exact, 'nan_bad': nan_b, 'inf_bad': inf_b, 'sent_bad': sent_b, 'stats_bad': stats_b, 'mismatches': mm}\n"
            "print(json.dumps({'status': 'PASS' if all_exact else 'FAIL', 'bit_exact_all': all_exact, 'summary': summary}, ensure_ascii=False))\n"
        )
        rc, out, cerr = ssh_exec(ctrl_host, user, ctrl_pw, ["python3", "-c", cmp_py, base_dir, cand_dir, json.dumps(bs_list), str(len(entries) * 8)], timeout=60)
        print(re.sub(r"[<>|&$`]", " ", (out.strip().splitlines()[-1] if out.strip() else json.dumps({"status": "FAIL", "err": cerr[-300:]})))[:32000])
        return 0

    raise ValueError(f"unsupported_action:{action}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "err": type(exc).__name__, "msg": re.sub(r"[<>|&$`'\"]", " ", str(exc))[:300]}))
        raise SystemExit(0)
