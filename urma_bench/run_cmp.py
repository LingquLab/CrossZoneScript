#!/usr/bin/env python3
"""Run TileXR feat/urma-64p-half16-rx urma_bench 32P vs 64P and QP comparisons."""
import argparse
import base64
import json
from pathlib import Path
import subprocess
import sys


def find_ma_script():
    home = Path.home()
    for base in (
        home / ".codex/plugins/cache/lingqulab/modelarts-worker-ssh",
        home / ".codex/.tmp/marketplaces/lingqulab/plugins/modelarts-worker-ssh",
    ):
        if base.exists():
            hits = sorted(base.rglob("modelarts_workers.py"), reverse=True)
            if hits:
                return hits[0]
    raise RuntimeError("modelarts_workers.py not found")


def ma_exec(ma_script, job_file, workers, cmd, timeout=120):
    p = subprocess.run(
        [sys.executable, str(ma_script), "exec", "--input", str(job_file),
         "--workers", workers, "--cmd", cmd, "--json", "--timeout", str(timeout)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout + 30,
    )
    raw = p.stdout.strip()
    data = json.loads(raw) if raw.startswith("{") else {"raw": raw[-1200:], "err": p.stderr[-600:]}
    return p.returncode, data


def stop_train(ma_script, job_file, workers, train_dir):
    cmd = (
        f"pkill -TERM -f '{train_dir}/train.py' 2>/dev/null || true; "
        "for i in $(seq 1 20); do "
        f"  pgrep -f '{train_dir}/train.py' >/dev/null || break; "
        "  sleep 1; "
        "done; "
        f"pkill -KILL -f '{train_dir}/train.py' 2>/dev/null || true; "
        "sleep 1; "
        f"python3 -c \"import subprocess; ls=[l for l in subprocess.check_output(['ps','-eo','pid,args'],text=True).splitlines() if '{train_dir}/train.py' in l and 'python3 -c' not in l]; print('REMAINING='+str(len(ls)))\""
    )
    return ma_exec(ma_script, job_file, workers, cmd, timeout=60)


def restore_train_exact(ma_script, job_file, workers, train_dir, train_py):
    py_code = (
        "import os, signal, subprocess, time; "
        f"d={train_dir!r}; py={train_py!r}; "
        "get=lambda: [l for l in subprocess.check_output(['ps','-eo','pid,args'],text=True).splitlines() if f'{d}/train.py' in l and 'python3 -c' not in l]; "
        "by_r={}; "
        "[by_r.setdefault(l.split()[-2], []).append(int(l.split()[0])) for l in get()]; "
        "[os.kill(pid, signal.SIGTERM) for pids in by_r.values() for pid in sorted(pids)[1:]]; "
        "[subprocess.Popen([py,f'{d}/train.py',str(r),'43200'], cwd=d, stdin=subprocess.DEVNULL, stdout=open(f'{d}/rank{r}.log','ab'), stderr=subprocess.STDOUT, start_new_session=True, close_fds=True) for r in range(8) if str(r) not in by_r]; "
        "time.sleep(2); "
        "print('TRAIN_EXACT='+str(len(get())))"
    )
    b64 = base64.b64encode(py_code.encode("utf-8")).decode("ascii")
    cmd = f"echo {b64} | base64 -d | python3 -"
    rc, data = ma_exec(ma_script, job_file, workers, cmd, timeout=60)
    if isinstance(data, dict) and data.get("workers"):
        return {w["name"]: (w.get("stdout") or "").strip() for w in data["workers"]}
    return {"rc": rc, "raw": str(data)[:400]}


def build_6_2(args, ma_script):
    job_file = Path(args["job_file"])
    user = args["user"]
    repo_dir = args["repo_dir"]
    sdk_dir = args["sdk_dir"]
    orig_bin_dir = args["orig_bin_dir"]
    out_dir = f"/mnt/sfsturbo/tilexr/workspaces/{user}/builds/urma_bench_6_2"

    build_sh = (
        "set -euo pipefail\n"
        "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
        f"OUT={out_dir!r}\n"
        f"REPO={repo_dir!r}\n"
        f"SDK={sdk_dir!r}\n"
        f"ORIG={orig_bin_dir!r}\n"
        'rm -rf "$OUT" && mkdir -p "$OUT/src" "$OUT/build"\n'
        'cp -a "$REPO/tools/urma_coalesce_bench/." "$OUT/src/"\n'
        'python3 - "$OUT/src/host/main.cpp" <<\'PY\'\n'
        'import pathlib, sys\n'
        'p = pathlib.Path(sys.argv[1])\n'
        's = p.read_text(encoding="utf-8")\n'
        'old = "((cfg.six == 8 || cfg.six == 16) && (cfg.two == 4 || cfg.two == 8 || cfg.two == 16));"\n'
        'new = "((cfg.six == 6 && cfg.two == 2) || ((cfg.six == 8 || cfg.six == 16) && (cfg.two == 4 || cfg.two == 8 || cfg.two == 16)));"\n'
        'assert old in s, "target line not found"\n'
        'p.write_text(s.replace(old, new, 1), encoding="utf-8")\n'
        'PY\n'
        'ARCH=$(uname -m)\n'
        'PLAT="$ASCEND_HOME_PATH/${ARCH}-linux"\n'
        'g++ -std=c++17 -O2 -Wno-deprecated-declarations \\\n'
        '  -I"$OUT/src" -I"$REPO/include" -I"$REPO/src/comm" -I"$REPO/3rdparty" \\\n'
        '  -I"$PLAT/include" -I"$PLAT/pkg_inc" -I"$PLAT/pkg_inc/runtime" \\\n'
        '  "$OUT/src/host/main.cpp" "$OUT/src/host/runtime.cpp" "$OUT/src/host/round.cpp" "$OUT/src/host/plan.cpp" \\\n'
        '  "$REPO/src/comm/tools/socket/tilexr_sock_exchange.cpp" \\\n'
        '  -L"$SDK/lib64" -L"$SDK/lib" -L"$ASCEND_HOME_PATH/lib64" -L"$PLAT/lib64" \\\n'
        '  -Wl,-rpath,"$SDK/lib64:$SDK/lib" \\\n'
        '  -ltile-comm -ltilexr-diagnostics -lascendcl -lruntime -lpthread \\\n'
        '  -o "$OUT/build/urma_bench"\n'
        'cp -a "$ORIG/urma_coalesce_kernel.o" "$OUT/build/urma_coalesce_kernel.o"\n'
        'ls -la "$OUT/build"\n'
        'sha256sum "$OUT/build/urma_bench" "$OUT/build/urma_coalesce_kernel.o"\n'
    )
    b64 = base64.b64encode(build_sh.encode("utf-8")).decode("ascii")
    rc, data = ma_exec(ma_script, job_file, "worker-0", f"echo {b64} | base64 -d | bash -s", timeout=120)
    w0 = data["workers"][0] if isinstance(data, dict) and data.get("workers") else data
    if rc != 0 or not (isinstance(w0, dict) and w0.get("ok")):
        sys.stderr.write(json.dumps({"build_err": w0}, ensure_ascii=False)[-2600:])
        return 1
    ref_workers = args.get("refresh_workers") or "worker-8,worker-9,worker-10,worker-11,worker-12,worker-13,worker-14,worker-15"
    rc_ref, _ = ma_exec(ma_script, job_file, ref_workers, f"ls -la {out_dir}/build >/dev/null && echo OK", timeout=45)
    print(json.dumps({"bin_dir": f"{out_dir}/build", "stdout": w0.get("stdout", ""), "cache_refresh_rc": rc_ref}, ensure_ascii=False, indent=2))
    return 0


def run_matrix(args, ma_script):
    job_file = Path(args["job_file"])
    user = args["user"]
    run_id = args["run_id"]
    workers_str = args["workers"]
    worker_list = workers_str.split(",")
    lead_worker = worker_list[0]
    worker_ips = args["worker_ips"]
    nnodes = len(worker_ips)
    master_ip = args["master_ip"]
    base_port = int(args.get("base_port", 28850))
    bin_dir = args["bin_dir"]
    sdk_dir = args["sdk_dir"]
    repo_dir = args["repo_dir"]
    cases_spec = args["cases"]
    pause_train_flag = bool(args.get("pause_train", True))
    restore_train_flag = bool(args.get("restore_train", True))
    train_dir = args["train_dir"]
    train_py = args["train_py"]

    # 1. Verify binary & ldd on lead_worker
    check_bin = (
        "set -euo pipefail\n"
        "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
        f'export LD_LIBRARY_PATH="{sdk_dir}/lib64:{sdk_dir}/lib:${{LD_LIBRARY_PATH:-}}"\n'
        f'test -x "{bin_dir}/urma_bench"\n'
        f'test -f "{bin_dir}/urma_coalesce_kernel.o"\n'
        f'if ldd "{bin_dir}/urma_bench" | grep -q "not found"; then\n'
        f'  ldd "{bin_dir}/urma_bench" | grep "not found" >&2\n'
        '  exit 2\n'
        'fi\n'
        'echo BIN_OK\n'
    )
    cb64 = base64.b64encode(check_bin.encode("utf-8")).decode("ascii")
    rc_b, data_b = ma_exec(ma_script, job_file, lead_worker, f"echo {cb64} | base64 -d | bash -s", timeout=45)
    wb0 = data_b["workers"][0] if isinstance(data_b, dict) and data_b.get("workers") else data_b
    if rc_b != 0 or not (isinstance(wb0, dict) and wb0.get("ok")):
        sys.stderr.write(json.dumps({"bin_check_err": wb0}, ensure_ascii=False)[:2400])
        return 1

    # 2. Check active colleague NPU processes on all participating workers
    check_py = (
        "import re, subprocess\n"
        "other = []\n"
        "for dev in range(8):\n"
        "    out = subprocess.check_output(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)], text=True)\n"
        "    for pid in re.findall('Process id:([0-9]+)', out):\n"
        "        try:\n"
        "            c = open(f'/proc/{pid}/cmdline', 'rb').read().replace(bytes([0]), b' ').decode('utf-8', 'replace').strip()\n"
        "        except Exception:\n"
        "            c = '?'\n"
        "        if 'synthetic-training-20261221T022447Z/train.py' not in c:\n"
        "            other.append(f'dev{dev}:{pid}:{c[:80]}')\n"
        "            break\n"
        "    if other: break\n"
        "if other: print(' | '.join(other))\n"
    )
    cpb64 = base64.b64encode(check_py.encode("utf-8")).decode("ascii")
    _, data_c = ma_exec(ma_script, job_file, workers_str, f"echo {cpb64} | base64 -d | python3 -", timeout=45)
    active_admin = [
        {"name": w.get("name"), "procs": (w.get("stdout") or "").strip()[:400]}
        for w in (data_c.get("workers") or [])
        if isinstance(data_c, dict) and (w.get("stdout") or "").strip()
    ]
    if active_admin:
        print(json.dumps({"blocked_by_admin": True, "active_admin": active_admin}, ensure_ascii=False, indent=2))
        return 0

    relaunch_done = None
    try:
        if pause_train_flag:
            stop_train(ma_script, job_file, workers_str, train_dir)

        out_root = f"/mnt/sfsturbo/tilexr/workspaces/{user}/runs/{run_id}"
        runner_py = (
            "import argparse, ipaddress, json, sys\n"
            "from pathlib import Path\n"
            f"sys.path.insert(0, {repo_dir + '/tools/urma_coalesce_bench'!r})\n"
            "import run as bench\n"
            f"SPECS = {json.dumps(cases_spec)}\n"
            "def main():\n"
            "    ap = argparse.ArgumentParser()\n"
            "    ap.add_argument('--node-index', type=int, required=True)\n"
            "    ap.add_argument('--output', type=Path, required=True)\n"
            "    a = ap.parse_args()\n"
            "    matrix = [\n"
            "        bench.Case(\n"
            "            scenario=s.get('scenario', 'clos_fullmesh'),\n"
            "            bs=int(s.get('bs', 1024)),\n"
            "            direction=s.get('direction', 'write'),\n"
            "            builder=s.get('builder', 'single'),\n"
            "            pack=int(s.get('pack', 1)),\n"
            "            batch=int(s.get('batch', 8)),\n"
            "            six=int(s['six']),\n"
            "            two=int(s['two']),\n"
            "            scope='expert_peer',\n"
            "            layout='direct',\n"
            "            sq_depth=int(s.get('sq_depth', 0)),\n"
            "            traffic='dispatch',\n"
            "            hidden=int(s.get('hidden', 10240)),\n"
            "            mesh_transport=s['mesh_transport'],\n"
            "            row_bytes=int(s.get('row_bytes', 10240)),\n"
            "            group_mode=s['group_mode'],\n"
            "            suite=s.get('suite', 'cmp'),\n"
            "            split_clos=bool(s.get('split_clos', False)),\n"
            "            notify_mode=s.get('notify_mode', 'none'),\n"
            "            phase_sync=s.get('phase_sync', 'per_qp'),\n"
            "            wqe_mode=s.get('wqe_mode', 'online'),\n"
            "        )\n"
            "        for s in SPECS\n"
            "    ]\n"
            "    settings = argparse.Namespace(\n"
            f"        build=Path({bin_dir!r}),\n"
            "        output=a.output,\n"
            f"        nodes={nnodes},\n"
            "        node_index=a.node_index,\n"
            f"        comm_ip=ipaddress.IPv4Address({master_ip!r}),\n"
            f"        port={base_port},\n"
            "        timeout=180,\n"
            "        devices=list(range(8)),\n"
            "        sq_depth=0,\n"
            "        resume=False,\n"
            "        max_cases_per_batch=0,\n"
            "        npu_proc_name='python3',\n"
            "        dry_run=False,\n"
            "    )\n"
            f"    binary = Path({bin_dir + '/urma_bench'!r}).resolve()\n"
            f"    elf = Path({bin_dir + '/urma_coalesce_kernel.o'!r}).resolve()\n"
            "    ranks = list(range(a.node_index * 8, (a.node_index + 1) * 8))\n"
            "    rc = bench.run_dispatch_batches(settings, matrix, binary, elf, ranks)\n"
            "    sys.exit(rc)\n"
            "if __name__ == '__main__':\n"
            "    main()\n"
        )
        cases_str = "\n".join(f"  {ip}) NODE_RANK={idx} ;;" for idx, ip in enumerate(worker_ips))
        helper_sh = (
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            'IP="$(hostname -I | awk \'{print $1}\')"\n'
            'case "$IP" in\n'
            f"{cases_str}\n"
            '  *) echo "Unknown IP: $IP" >&2; exit 2 ;;\n'
            "esac\n"
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
            f'export LD_LIBRARY_PATH="{sdk_dir}/lib64:{sdk_dir}/lib:${{LD_LIBRARY_PATH:-}}"\n'
            f'export PYTHONPYCACHEPREFIX="/tmp/tilexr/{user}/pycache_{run_id}"\n'
            f'export ASCEND_PROCESS_LOG_PATH="/tmp/tilexr/{user}/plog_{run_id}_n${{NODE_RANK}}"\n'
            "export ASCEND_SLOG_PRINT_TO_STDOUT=0\n"
            'mkdir -p "$PYTHONPYCACHEPREFIX" "$ASCEND_PROCESS_LOG_PATH"\n'
            f'python3 "{out_root}/launch.py" --node-index "$NODE_RANK" --output "{out_root}/node_${{NODE_RANK}}"\n'
        )
        rb64 = base64.b64encode(runner_py.encode("utf-8")).decode("ascii")
        hb64 = base64.b64encode(helper_sh.encode("utf-8")).decode("ascii")
        setup_cmd = (
            f"mkdir -p {out_root} && "
            f"echo {rb64} | base64 -d > {out_root}/launch.py && "
            f"echo {hb64} | base64 -d > {out_root}/run.sh && "
            f"chmod +x {out_root}/run.sh && ls {out_root}/launch.py {out_root}/run.sh >/dev/null"
        )
        rc_w, _ = ma_exec(ma_script, job_file, lead_worker, setup_cmd, timeout=45)
        if rc_w != 0:
            raise RuntimeError("failed to write runner scripts")
        ma_exec(ma_script, job_file, workers_str, f"ls {out_root}/run.sh {bin_dir}/urma_bench >/dev/null", timeout=30)

        rc_r, data_r = ma_exec(ma_script, job_file, workers_str, f"bash {out_root}/run.sh", timeout=420)
        wstat = []
        for w in (data_r.get("workers") or []) if isinstance(data_r, dict) else []:
            wstat.append({
                "name": w.get("name"),
                "ok": w.get("ok"),
                "rc": w.get("exit_code"),
                "out_tail": (w.get("stdout") or "")[-300:],
                "err_tail": (w.get("stderr") or "")[-300:],
            })

        # Collect node_0 results even if some cases failed
        collect_py = (
            "import json, pathlib\n"
            f"root = pathlib.Path({out_root + '/node_0'!r})\n"
            "items = []\n"
            "for rf in sorted(root.glob('*/result.json')):\n"
            "    d = json.loads(rf.read_text(encoding='utf-8'))\n"
            "    c = d['case']\n"
            "    bw = d.get('bandwidth_gb_s_per_rank', {})\n"
            "    us = d.get('slowest_rank_us', {})\n"
            "    rec = {\n"
            "        'name': rf.parent.name,\n"
            "        'world': d.get('world'),\n"
            "        'group_mode': c.get('group_mode'),\n"
            "        'six': c.get('six'), 'two': c.get('two'),\n"
            "        'mesh_transport': c.get('mesh_transport'),\n"
            "        'wqe_mode': c.get('wqe_mode'), 'batch': c.get('batch'),\n"
            "        'split_clos': c.get('split_clos'),\n"
            "        'slowest_us_p50': round(us.get('p50', 0), 3),\n"
            "        'slowest_us_min': round(us.get('min', 0), 3),\n"
            "        'slowest_us_max': round(us.get('max', 0), 3),\n"
            "        'bw_total_p50': round(bw.get('total', {}).get('p50', 0), 3),\n"
            "        'bw_total_max': round(bw.get('total', {}).get('max', 0), 3),\n"
            "        'bw_clos_p50': round(bw.get('clos', {}).get('p50', 0), 3),\n"
            "        'bw_clos_max': round(bw.get('clos', {}).get('max', 0), 3),\n"
            "        'payload_bytes': d.get('payload_bytes'),\n"
            "        'clos_qp_group_bytes': d.get('clos_qp_group_bytes'),\n"
            "        'mesh_transport_bytes': d.get('mesh_transport_bytes'),\n"
            "        'doorbells': d.get('doorbells'),\n"
            "        'max_sq_bb_per_qp': d.get('max_sq_bb_per_qp'),\n"
            "        'max_cqes_per_qp': d.get('max_cqes_per_qp'),\n"
            "    }\n"
            "    if d.get('rounds') and 'avg_wqe_build_ns' in d['rounds'][0]:\n"
            "        rec['avg_wqe_build_ns'] = round(d['rounds'][0]['avg_wqe_build_ns'], 2)\n"
            "        rec['avg_wqe_sq_copy_ns'] = round(d['rounds'][0]['avg_wqe_sq_copy_ns'], 2)\n"
            "    items.append(rec)\n"
            "err_logs = {}\n"
            "for bf in sorted((root / 'batches').glob('*/rank0.log')):\n"
            "    txt = bf.read_text(errors='replace')\n"
            "    if 'FAIL' in txt or 'Error' in txt or 'Exception' in txt or 'PASS_BATCH' not in txt:\n"
            "        err_logs[bf.parent.name] = txt[-800:]\n"
            "print(json.dumps({'results': items, 'err_logs': err_logs}, ensure_ascii=False))\n"
        )
        col_b64 = base64.b64encode(collect_py.encode("utf-8")).decode("ascii")
        _, d_col = ma_exec(ma_script, job_file, lead_worker, f"echo {col_b64} | base64 -d | python3 -", timeout=60)
        collected = {}
        try:
            collected = json.loads(d_col["workers"][0]["stdout"].strip())
        except Exception as exc:
            collected = {"parse_error": str(exc), "raw": str(d_col)[:600]}

        if restore_train_flag:
            relaunch_done = restore_train_exact(ma_script, job_file, workers_str, train_dir, train_py)

        out = {
            "run_id": run_id,
            "nnodes": nnodes,
            "bin_dir": bin_dir,
            "run_rc": rc_r,
            "workers_ok": all(w["ok"] for w in wstat) if wstat else False,
            "collected": collected,
            "train_restore": relaunch_done,
        }
        if not out["workers_ok"] or not collected.get("results"):
            out["wstat"] = wstat
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        if relaunch_done is None and bool(args.get("restore_on_error", True)):
            relaunch_done = restore_train_exact(ma_script, job_file, workers_str, train_dir, train_py)
        sys.stderr.write(json.dumps({"error": str(exc)[:2200], "train_restore": relaunch_done}, ensure_ascii=False)[:2800])
        return 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    ma_script = find_ma_script()
    action = args["action"]
    if action == "run_matrix":
        return run_matrix(args, ma_script)
    if action == "build_6_2":
        return build_6_2(args, ma_script)
    if action == "restore_train":
        res = restore_train_exact(
            ma_script, Path(args["job_file"]), args["workers"],
            args["train_dir"], args["train_py"],
        )
        print(json.dumps({"train_restore": res}, ensure_ascii=False, indent=2))
        return 0
    raise ValueError(f"unknown action: {action}")


if __name__ == "__main__":
    sys.exit(main())
