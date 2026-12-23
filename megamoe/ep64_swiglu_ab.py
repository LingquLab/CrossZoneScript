#!/usr/bin/env python3
import base64, concurrent.futures, gzip, hashlib, json, os, pathlib, subprocess, sys

SW_K_B64 = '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'
SW_S_B64 = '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'
SW_K_SHA = '45348a9268f8'
SW_S_SHA = 'ed02c7fde5ed'

SSH = "C:/Windows/System32/OpenSSH/ssh.exe"
CFG = str(pathlib.Path.home() / ".ssh" / "config_ma_4f641ec7")
MASTER_IP = "10.129.108.50"
BASE_SRC = "/mnt/sfsturbo/tilexr/workspaces/hapi-hzy/repos/DeepGEMM-Ascend-ee0fb6c288d3"
DHP_WS = "/mnt/sfsturbo/tilexr/workspaces/hapi-dhp"
RUN_ROOT = DHP_WS + "/runs/20261223_swiglu_vD_ep64"
REPO_BASE = DHP_WS + "/repos/DeepGEMM-Ascend-base-ee0fb6c"
REPO_SW = DHP_WS + "/repos/DeepGEMM-Ascend-swiglu-vD"
BIN_BASE = RUN_ROOT + "/bin_base"
BIN_SW = RUN_ROOT + "/bin_swiglu_vD"
SDK = "/usr/local/Ascend/cann-9.2.2"
TILEXR = "/mnt/sfsturbo/tilexr/workspaces/c00996840/installs/tilexr-sdk"

def run_ssh(host, cmd, stdin_text=None, timeout=180):
    return subprocess.run(
        [SSH, "-F", CFG, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, cmd],
        input=stdin_text, capture_output=True, text=True, timeout=timeout,
    )

def do_build():
    cfg_json = json.dumps({
        "sw_k": SW_K_B64, "sw_s": SW_S_B64, "ksha": SW_K_SHA, "ssha": SW_S_SHA,
        "run_root": RUN_ROOT, "repo_base": REPO_BASE, "repo_sw": REPO_SW,
        "base_src": BASE_SRC, "sdk": SDK, "tilexr": TILEXR,
        "bin_base": BIN_BASE, "bin_sw": BIN_SW,
    })
    remote_py = (
        "import base64, gzip, hashlib, json, os, shutil, subprocess, sys\n"
        f"C = json.loads({cfg_json!r})\n"
        "SW_K = gzip.decompress(base64.b64decode(C['sw_k']))\n"
        "SW_S = gzip.decompress(base64.b64decode(C['sw_s']))\n"
        "assert hashlib.sha256(SW_K).hexdigest()[:12] == C['ksha']\n"
        "assert hashlib.sha256(SW_S).hexdigest()[:12] == C['ssha']\n"
        "os.makedirs(C['run_root'], exist_ok=True)\n"
        "for dst in (C['repo_base'], C['repo_sw']):\n"
        "    if os.path.exists(dst): shutil.rmtree(dst)\n"
        "    shutil.copytree(C['base_src'], dst, symlinks=True)\n"
        "open(C['repo_sw'] + '/deep_gemm/include/deep_gemm/megamoe_pooled/swiglu/swiglu_kernel.hpp', 'wb').write(SW_K)\n"
        "open(C['repo_sw'] + '/deep_gemm/include/deep_gemm/megamoe_pooled/swiglu/swiglu_scheduler.hpp', 'wb').write(SW_S)\n"
        "fp = C['repo_sw'] + '/tests/megamoe_pooled/full5_profiled_npu.asc'\n"
        "txt = open(fp, encoding='utf-8').read()\n"
        "if 'engine.finalize();' not in txt:\n"
        "    anchor = '        run, local_id, pool_size, timed_compute, done_counter, &recorder);'\n"
        "    assert anchor in txt, 'anchor not found'\n"
        "    txt = txt.replace(anchor, anchor + '\\n    engine.finalize();', 1)\n"
        "    open(fp, 'w', encoding='utf-8').write(txt)\n"
        "print('PATCH_OK sw_k=' + C['ksha'] + ' sw_s=' + C['ssha'], flush=True)\n"
        "tmp_base = '/tmp/tilexr/hapi-dhp/ma-job-4f641ec7/build_base'\n"
        "tmp_sw = '/tmp/tilexr/hapi-dhp/ma-job-4f641ec7/build_swiglu_vD'\n"
        "os.makedirs(tmp_base, exist_ok=True)\n"
        "os.makedirs(tmp_sw, exist_ok=True)\n"
        "env = os.environ.copy()\n"
        "env['ASCEND_HOME_PATH'] = C['sdk']\n"
        "env['TILEXR_PREFIX'] = C['tilexr']\n"
        "env['TILEXR_INCLUDE_DIR'] = C['tilexr'] + '/include'\n"
        "env['TILEXR_LIBRARY_DIR'] = C['tilexr'] + '/lib64'\n"
        "p1 = subprocess.Popen(['bash', C['repo_base'] + '/tests/megamoe_pooled/run_full5_distributed.sh', 'build', tmp_base], env=env, stdout=open(tmp_base + '/build.log', 'w'), stderr=subprocess.STDOUT)\n"
        "p2 = subprocess.Popen(['bash', C['repo_sw'] + '/tests/megamoe_pooled/run_full5_distributed.sh', 'build', tmp_sw], env=env, stdout=open(tmp_sw + '/build.log', 'w'), stderr=subprocess.STDOUT)\n"
        "rc1, rc2 = p1.wait(), p2.wait()\n"
        "if rc1 != 0 or rc2 != 0:\n"
        "    print('BUILD_FAIL rc1=%d rc2=%d' % (rc1, rc2))\n"
        "    if rc1 != 0: print('BASE_LOG:\\n' + open(tmp_base + '/build.log').read()[-1200:])\n"
        "    if rc2 != 0: print('SW_LOG:\\n' + open(tmp_sw + '/build.log').read()[-1200:])\n"
        "    sys.exit(1)\n"
        "for sdir, ddir in ((tmp_base, C['bin_base']), (tmp_sw, C['bin_sw'])):\n"
        "    os.makedirs(ddir, exist_ok=True)\n"
        "    for fn in ('full5_distributed.o', 'full5_distributed_profiled.o', 'full5_distributed_host'):\n"
        "        td = ddir + '/' + fn + '.tmp'\n"
        "        shutil.copy2(sdir + '/' + fn, td)\n"
        "        os.replace(td, ddir + '/' + fn)\n"
        "print('BUILD_BOTH_OK', flush=True)\n"
    )
    r = run_ssh("ma4-w0", "python3 -", stdin_text=remote_py, timeout=360)
    lines = [l for l in r.stdout.splitlines() if l.startswith(("PATCH_OK", "BUILD_", "BASE_LOG", "SW_LOG")) or "error:" in l]
    print("\n".join(lines) if lines else r.stdout[-800:])
    if r.returncode != 0:
        sys.exit(r.returncode)
    def refresh(i):
        rr = run_ssh(f"ma4-w{i}", f"ls -l {BIN_BASE} {BIN_SW} >/dev/null && echo OK_{i}", timeout=20)
        return rr.returncode == 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=7) as ex:
        oks = list(ex.map(refresh, range(1, 8)))
    print("NFS_REFRESH_W1_W7:", sum(oks), "/7")

def do_run(cases):
    def chk_idle(i):
        r = run_ssh(f"ma4-w{i}", "npu-smi info | grep -c 'No running processes found' || true", timeout=20)
        for ln in reversed(r.stdout.splitlines()):
            if ln.strip().isdigit():
                return int(ln.strip())
        return -1
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        idles = list(ex.map(chk_idle, range(8)))
    print("IDLE_W0_W7:", idles)
    if any(x != 8 for x in idles):
        print("ABORT: not all 64 NPUs idle")
        sys.exit(1)

    for c in cases:
        name = c["name"]
        bdir = BIN_BASE if c["ver"] == "base" else BIN_SW
        repo = REPO_BASE if c["ver"] == "base" else REPO_SW
        shared = int(c.get("shared", 1))
        nw = int(c.get("nw", 16))
        nd = int(c.get("nd", 16))
        ns = int(c.get("ns", 16))
        nc = int(c.get("nc", 16))
        port = int(c.get("port", 29910))
        verify = int(c.get("verify", 1))
        ldir = f"{RUN_ROOT}/logs/{name}"
        pdir = f"{RUN_ROOT}/prof/{name}"
        def run_node(nr):
            cmd = (
                f"export ASCEND_HOME_PATH={SDK} && source $ASCEND_HOME_PATH/set_env.sh 2>/dev/null || true; "
                f"export LD_LIBRARY_PATH={TILEXR}/lib64:$ASCEND_HOME_PATH/lib64:${{LD_LIBRARY_PATH:-}}; "
                f"export PYTHONPYCACHEPREFIX=/tmp/tilexr/hapi-dhp/ma-job-4f641ec7/pycache; "
                f"mkdir -p {ldir} {pdir} /tmp/tilexr/hapi-dhp/ma-job-4f641ec7/pycache; "
                f"python3 {repo}/tests/megamoe_pooled/run_full5_distributed.py "
                f"--nnodes 8 --node-rank {nr} --local-ranks 8 "
                f"--master-addr {MASTER_IP} --master-port {port} "
                f"--build-dir {bdir} --log-dir {ldir}/node{nr} --profile-dir {pdir} "
                f"--tokens 1024 --local-experts 6 --topk 8 --shared {shared} "
                f"--hidden 5120 --intermediate 2304 "
                f"--ng 32 --nw {nw} --nd {nd} --ns {ns} --nc {nc} "
                f"--gmm-opt 23 --verify {verify} --warmup 2 --iterations 5 --profile 1 --timeout 120"
            )
            r = run_ssh(f"ma4-w{nr}", cmd, timeout=160)
            return (nr, r.returncode, r.stdout[-1200:], r.stderr[-400:])
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            results = list(ex.map(run_node, range(8)))
        bad = [(nr, rc, out[-300:], err[-200:]) for nr, rc, out, err in results if rc != 0]
        if bad:
            print(f"CASE {name} FAIL: {bad[:2]}")
            continue
        n0_out = results[0][2]
        bench_ln = [l.strip() for l in n0_out.splitlines() if "FULL5_BENCH_SUMMARY" in l or "FULL5_VERIFY" in l]
        parse_py = (
            "import json, glob\n"
            f"pdir = {pdir!r}\n"
            "cs = json.load(open(pdir + '/profile_cluster_summary.json'))\n"
            "rs = cs['ranks']\n"
            "def s(k):\n"
            "    v = sorted(r[k] for r in rs)\n"
            "    return [round(v[0],1), round(v[len(v)//2],1), round(v[-1],1)]\n"
            "keys = ['total_wall_us','d_end_us','w_end_us','g_end_us','g_busy_mean_us','g_aic_util_pct','g_act_wait_mean_us','s_end_us','s_util_pct','c_data_done_us','gap_g_to_c_data_us','gap_c_reduce_us']\n"
            "out = {k: s(k) for k in keys}\n"
            "tf = sorted(glob.glob(pdir + '/chrome_trace_slowest*.json'))[0]\n"
            "d = json.load(open(tf))\n"
            "evs = [e for e in (d['traceEvents'] if isinstance(d, dict) else d) if e.get('ph') == 'X']\n"
            "sl = sorted(e['dur'] for e in evs if e.get('pid') == 3 and e.get('name') == 'S_Slice')\n"
            "sr = sum(e['dur'] for e in evs if e.get('pid') == 3 and e.get('name') == 'S_RetirePub')\n"
            "out['s_slice_n'] = len(sl)\n"
            "out['s_slice_mean_p50_p95'] = [round(sum(sl)/len(sl),2), round(sl[len(sl)//2],2), round(sl[int(len(sl)*0.95)],2)] if sl else []\n"
            "out['s_retire_mean'] = round(sr / max(len(sl), 1), 2)\n"
            "print('PROF_JSON=' + json.dumps(out))\n"
        )
        pr = run_ssh("ma4-w0", "python3 -", stdin_text=parse_py, timeout=30)
        pjson = [l for l in pr.stdout.splitlines() if l.startswith("PROF_JSON=")]
        print(f"=== {name} (ver={c['ver']} F={shared} {nw}W{nd}D{ns}S{nc}C) ===")
        for bl in bench_ln:
            print("  " + bl)
        print("  " + (pjson[0] if pjson else "NO_PROF"))

def main():
    args = {}
    if "--args-file" in sys.argv:
        p = sys.argv[sys.argv.index("--args-file") + 1]
        args = json.loads(open(p, encoding="utf-8").read())
    elif os.environ.get("CROSS_ZONE_ARGS"):
        args = json.loads(os.environ["CROSS_ZONE_ARGS"])
    elif len(sys.argv) > 1:
        args = json.loads(sys.argv[1])
    mode = args.get("mode", "build")
    if mode == "build":
        do_build()
    elif mode == "run":
        do_run(args["cases"])
    else:
        print("Unknown mode:", mode)
        sys.exit(2)

if __name__ == "__main__":
    main()
