import concurrent.futures
import json
import subprocess
import sys
import time

SSH = r"C:\Windows\System32\OpenSSH\ssh.exe"
CFG = r"C:\Users\d00943142\.ssh\config_ma_4f641ec7"
REPO = "/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/repos/DeepGEMM-Ascend-sh-faststart-9081ac5"
BUILD = "/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/builds/sh_faststart_9081ac5"
RUN_ROOT = "/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/runs/20261223_sh_faststart_9081ac5"
KA_CTL = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/dht-ep64-server-93594e5/keepalive_ctl.py"
KA_STATE = "/tmp/dhp_ka_state_sh.json"
MASTER_ADDR = "10.129.108.50"


def ssh_run(host, cmd, timeout=180):
    return subprocess.run(
        [SSH, "-F", CFG, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, cmd],
        capture_output=True,
        timeout=timeout,
    )


def probe_node_procs(i):
    py_code = (
        "import json, os, subprocess\n"
        "o = subprocess.check_output(['npu-smi', 'info'], text=True, errors='replace')\n"
        "pids = set()\n"
        "for ln in o.splitlines():\n"
        "    if '|' not in ln:\n"
        "        continue\n"
        "    parts = [p.strip() for p in ln.split('|')]\n"
        "    if len(parts) >= 4 and parts[1].isdigit() and parts[2].isdigit():\n"
        "        pids.add(int(parts[2]))\n"
        "ka = 0\n"
        "other = []\n"
        "for pid in sorted(pids):\n"
        "    try:\n"
        "        raw = open(f'/proc/{pid}/cmdline', 'rb').read()\n"
        "        cmd = ' '.join(x.decode('utf-8', 'replace') for x in raw.split(bytes([0])) if x)\n"
        "    except Exception:\n"
        "        cmd = ''\n"
        "    if 'synthetic-training' in cmd or 'train.py' in cmd:\n"
        "        ka += 1\n"
        "    else:\n"
        "        other.append(f'{pid}:{cmd[:60]}')\n"
        "print('PROBE_JSON=' + json.dumps({'ka': ka, 'other': other}))\n"
    )
    r = ssh_run(f"ma4-w{i}", "python3 -", timeout=25)
    # pass py_code via subprocess input instead of quoting
    r = subprocess.run(
        [SSH, "-F", CFG, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", f"ma4-w{i}", "python3 -"],
        input=py_code.encode("utf-8"),
        capture_output=True,
        timeout=25,
    )
    txt = r.stdout.decode("utf-8", "replace")
    for ln in txt.splitlines():
        if ln.startswith("PROBE_JSON="):
            d = json.loads(ln[len("PROBE_JSON="):])
            return (i, d["ka"], d["other"])
    return (i, -1, ["PROBE_FAIL"])


def check_idle(i):
    r = ssh_run(f"ma4-w{i}", "npu-smi info | grep -c 'No running processes found' || true", timeout=25)
    lines = [ln.strip() for ln in r.stdout.decode("utf-8", "replace").splitlines() if ln.strip().isdigit()]
    return int(lines[-1]) if lines else -1


def stop_ka_node(i):
    r = ssh_run(f"ma4-w{i}", f"python3 {KA_CTL} stop_train {KA_STATE}", timeout=30)
    lines = [ln.strip() for ln in r.stdout.decode("utf-8", "replace").splitlines() if "KA_JSON=" in ln]
    return (i, r.returncode, lines[-1] if lines else "")


def restart_ka_node(i):
    r = ssh_run(f"ma4-w{i}", f"python3 {KA_CTL} restart_train {KA_STATE}", timeout=30)
    lines = [ln.strip() for ln in r.stdout.decode("utf-8", "replace").splitlines() if "KA_JSON=" in ln]
    return (i, r.returncode, lines[-1] if lines else "")


def run_case(name, nw, nd, ns, nc, shared_emit, port):
    cdir = f"{RUN_ROOT}/{name}"
    pdir = f"{cdir}/profile"
    ldir = f"{cdir}/logs"
    ssh_run("ma4-w1", f"rm -rf {cdir} && mkdir -p {pdir} {ldir}", timeout=20)

    def launch_node(rank_idx):
        cmd = (
            "set -euo pipefail; "
            "export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2; "
            "source $ASCEND_HOME_PATH/set_env.sh >/dev/null 2>&1 || true; "
            "export LD_LIBRARY_PATH=/mnt/sfsturbo/tilexr/workspaces/c00996840/installs/tilexr-sdk/lib64:${LD_LIBRARY_PATH:-}; "
            f"cd {REPO}; "
            f"python3 tests/megamoe_pooled/run_full5_distributed.py "
            f"--nnodes 8 --node-rank {rank_idx} --local-ranks 8 "
            f"--master-addr {MASTER_ADDR} --master-port {port} "
            f"--build-dir {BUILD} --log-dir {ldir} --profile-dir {pdir} "
            f"--tokens 1024 --local-experts 6 --topk 6 --shared 1 "
            f"--nw {nw} --nd {nd} --ns {ns} --nc {nc} "
            f"--shared-emit {shared_emit} --gmm-opt 23 "
            f"--verify 1 --warmup 2 --iterations 3 --profile 1 --timeout 120"
        )
        r = ssh_run(f"ma4-w{rank_idx}", cmd, timeout=150)
        return (rank_idx, r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace"))

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(launch_node, range(8)))

    bad = [(idx, rc, err[-400:]) for idx, rc, _, err in results if rc != 0]
    if bad:
        print(f"=== {name} FAILED ===")
        for idx, rc, err in bad[:3]:
            print(f"  node={idx} rc={rc} err={err.strip()}")
        return False

    # Parse profile_cluster_summary.json + rank0 chrome trace on ma4-w1
    parse_py = (
        "import glob, json, statistics\n"
        f"pdir = {pdir!r}\n"
        f"ldir = {ldir!r}\n"
        "logs = sorted(glob.glob(ldir + '/full5-node0-*/rank_0.log'))\n"
        "verify_lines, bench_lines = [], []\n"
        "if logs:\n"
        "    for ln in open(logs[-1], encoding='utf-8', errors='replace'):\n"
        "        s = ln.strip()\n"
        "        if s.startswith('FULL5_VERIFY '): verify_lines.append(s)\n"
        "        elif s.startswith('FULL5_BENCH_SUMMARY '): bench_lines.append(s)\n"
        "cs_path = pdir + '/profile_cluster_summary.json'\n"
        "cs = json.load(open(cs_path, encoding='utf-8'))\n"
        "ranks = cs.get('ranks', cs) if isinstance(cs, dict) else cs\n"
        "def mpm(key):\n"
        "    vals = [r[key] for r in ranks if key in r]\n"
        "    if not vals: return None\n"
        "    vals.sort()\n"
        "    return [round(vals[0], 2), round(vals[len(vals)//2], 2), round(vals[-1], 2)]\n"
        "keys = ['total_wall_us','d_end_us','w_end_us','g_end_us','g_first_gmm2_us','g_aic_util_pct',"
        "'s_end_us','s_util_pct','s_first_shared_x_us','s_shared_emit_mean_us',"
        "'c_data_done_us','gap_g_to_c_data_us','gap_c_reduce_us']\n"
        "prof = {k: mpm(k) for k in keys}\n"
        "traces = sorted(glob.glob(pdir + '/chrome_trace_rank0_*.json'))\n"
        "tr_info = {}\n"
        "if traces:\n"
        "    evs = json.load(open(traces[-1], encoding='utf-8')).get('traceEvents', [])\n"
        "    def stat(name, pid=None):\n"
        "        xs = [e for e in evs if e.get('ph')=='X' and e.get('name')==name and (pid is None or e.get('pid')==pid)]\n"
        "        if not xs: return {'n': 0}\n"
        "        ts0 = min(e['ts'] for e in xs)\n"
        "        ts1 = max(e['ts'] + e['dur'] for e in xs)\n"
        "        durs = [e['dur'] for e in xs]\n"
        "        blks = sorted(set(e.get('args', {}).get('a0') for e in xs if 'args' in e))\n"
        "        return {'n': len(xs), 'ts': [round(ts0,2), round(ts1,2)], 'dur_mean': round(sum(durs)/len(durs),2), 'dur_max': round(max(durs),2), 'blks': blks[:10]}\n"
        "    tr_info = {\n"
        "        'D_SharedBlockEmit': stat('SharedBlockEmit', 0),\n"
        "        'S_SharedEmit': stat('S_SharedEmit', 3),\n"
        "        'D_Stage0Reset': stat('Stage0Reset', 0),\n"
        "        'D_FusedRoute': stat('FusedRouteMetaCount', 0),\n"
        "        'G_SharedGMM1': stat('SharedGMM1', 2),\n"
        "        'G_SharedGMM2': stat('SharedGMM2', 2),\n"
        "    }\n"
        "print('PARSE_JSON=' + json.dumps({'verify': verify_lines, 'bench': bench_lines, 'prof': prof, 'trace': tr_info}))\n"
    )
    pr = subprocess.run(
        [SSH, "-F", CFG, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "ma4-w1", "python3 -"],
        input=parse_py.encode("utf-8"),
        capture_output=True,
        timeout=30,
    )
    txt = pr.stdout.decode("utf-8", "replace")
    parsed = None
    for ln in txt.splitlines():
        if ln.startswith("PARSE_JSON="):
            parsed = json.loads(ln[len("PARSE_JSON="):])
            break
    print(f"=== {name} ({nw}W{nd}D{ns}S{nc}C emit={shared_emit}) ===")
    if parsed:
        for v in parsed["verify"]:
            print("  " + v)
        for b in parsed["bench"]:
            print("  " + b)
        print("  PROF=" + json.dumps(parsed["prof"]))
        print("  TRACE=" + json.dumps(parsed["trace"]))
    else:
        print("  PARSE_FAILED:", txt[:300], pr.stderr.decode("utf-8", "replace")[:300])
    return True


def main():
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        procs = list(ex.map(probe_node_procs, range(8)))
    print("PRE_PROCS:", procs)
    if any(other for _, _, other in procs):
        print("ABORT: non-keepalive process active on w0..w7")
        sys.exit(1)

    stopped = False
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            st = list(ex.map(stop_ka_node, range(8)))
        stopped = True
        print("STOP_KA:", [(i, rc) for i, rc, _ in st], "sample=", st[0][2])
        time.sleep(1.0)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            idle = list(ex.map(check_idle, range(8)))
        print("IDLE_AFTER_STOP:", idle)
        if idle != [8] * 8:
            print("ABORT: not all 64 NPUs idle after stop_train")
            sys.exit(1)

        cases = [
            ("base_9081ac5_disp_16S16C", 16, 16, 16, 16, "dispatch", 29720),
            ("fast_9081ac5_swiglu_16S16C", 16, 16, 16, 16, "swiglu", 29721),
            ("base_9081ac5_disp_12W8S28C", 12, 16, 8, 28, "dispatch", 29722),
            ("fast_9081ac5_swiglu_12W8S28C", 12, 16, 8, 28, "swiglu", 29723),
        ]
        all_ok = True
        for name, nw, nd, ns, nc, emit, port in cases:
            ok = run_case(name, nw, nd, ns, nc, emit, port)
            if not ok:
                all_ok = False
        if not all_ok:
            sys.exit(1)
    finally:
        if stopped:
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
                rs = list(ex.map(restart_ka_node, range(8)))
            print("RESTART_KA:", [(i, rc) for i, rc, _ in rs], "sample=", rs[0][2])


if __name__ == "__main__":
    main()
