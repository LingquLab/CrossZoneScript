#!/usr/bin/env python3
"""Build and run incremental EP32 BS1024 E6 Combine-only (plain + d7) ablations."""
import argparse
import base64
import io
import json
import shutil
import tarfile
import tempfile
import warnings
from pathlib import Path
import posixpath
import re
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


def run_cmd(argv, cwd=None, timeout=300):
    return subprocess.run(
        argv, cwd=cwd, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


def ma_exec(ma_script, job_file, workers, cmd, timeout=120):
    p = run_cmd(
        [sys.executable, str(ma_script), "exec", "--input", str(job_file),
         "--workers", workers, "--cmd", cmd, "--json", "--timeout", str(timeout)],
        timeout=timeout + 30,
    )
    raw = p.stdout.strip()
    data = json.loads(raw) if raw.startswith("{") else {"raw": raw[-1200:], "err": p.stderr[-600:]}
    return p.returncode, data


def stop_train(ma_script, job_file, workers, train_dir):
    cmd = (
        f"pkill -TERM -f '{train_dir}/train.py' 2>/dev/null || true; "
        "pkill -TERM -f 'python.*train\\.py' 2>/dev/null || true; "
        "for i in $(seq 1 20); do "
        "  pgrep -f 'train\\.py' >/dev/null || break; "
        "  sleep 1; "
        "done; "
        f"pkill -KILL -f '{train_dir}/train.py' 2>/dev/null || true; "
        "pkill -KILL -f 'python.*train\\.py' 2>/dev/null || true; "
        "sleep 1; "
        "python3 -c \"import subprocess; ls=[l for l in subprocess.check_output(['ps','-eo','pid,args'],text=True).splitlines() if 'train.py' in l and 'python3 -c' not in l]; print('REMAINING='+str(len(ls)))\""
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


def export_commit_to_dir(green_repo: Path, commit: str, out_dir: Path):
    p = subprocess.run(
        ["git", "-C", str(green_repo), "archive", "--format=tar", commit],
        capture_output=True, timeout=120,
    )
    if p.returncode != 0:
        raise RuntimeError(f"git archive {commit} failed: {p.stderr.decode('utf-8', 'replace')[-800:]}")
    out_dir.mkdir(parents=True, exist_ok=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with tarfile.open(fileobj=io.BytesIO(p.stdout), mode="r:") as tf:
            if hasattr(tarfile, "data_filter"):
                tf.extractall(path=out_dir, filter="data")
            else:
                tf.extractall(path=out_dir)


def build_all(args, ma_script):
    job_file = Path(args["job_file"])
    user = args["user"]
    green_repo = Path(args["green_repo"])
    sdk_prefix = args["sdk_prefix"]
    commits = args["commits"]
    build_worker = args.get("build_worker") or "worker-0"
    cache_workers = args.get("cache_workers") or "worker-1,worker-2,worker-3"

    r_fetch = run_cmd(["git", "-C", str(green_repo), "fetch", "origin", "codex/megamoe-pooled-combine"], timeout=120)
    if r_fetch.returncode != 0:
        sys.stderr.write("git fetch failed: " + (r_fetch.stdout + r_fetch.stderr)[-1000:])
        return 1

    out = {"uploaded": {}, "built": {}}
    uploaded_by_commit = {}
    for item in commits:
        tag = item["tag"]
        commit = item["commit"]
        dest = f"/mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-{tag}"
        if commit in uploaded_by_commit:
            src_dest = uploaded_by_commit[commit]
            rc_cp, data_cp = ma_exec(
                ma_script, job_file, build_worker,
                f"rm -rf {dest} && cp -a {src_dest} {dest} && rm -rf {dest}/.build && echo CP_OK",
                timeout=90,
            )
            if rc_cp != 0:
                sys.stderr.write(f"cp {tag} failed: " + str(data_cp)[-1000:])
                return 1
            out["uploaded"][tag] = {"commit": commit, "dest": dest, "copied_from": src_dest}
        else:
            tmp_export = Path(tempfile.mkdtemp(prefix=f"comb_export_{tag}_"))
            try:
                export_commit_to_dir(green_repo, commit, tmp_export)
                p_up = run_cmd(
                    [sys.executable, str(ma_script), "upload", "--input", str(job_file),
                     "--src", str(tmp_export), "--dest", dest, "--kind", "repo", "--user", user, "--json", "--timeout", "300"],
                    timeout=330,
                )
                if p_up.returncode != 0:
                    sys.stderr.write(f"upload {tag} failed: " + (p_up.stdout + p_up.stderr)[-1200:])
                    return 1
                up_json = json.loads(p_up.stdout) if p_up.stdout.strip().startswith("{") else p_up.stdout[-400:]
                out["uploaded"][tag] = {"commit": commit, "dest": dest, "elapsed_s": up_json.get("elapsed_s") if isinstance(up_json, dict) else None}
                uploaded_by_commit[commit] = dest
            finally:
                shutil.rmtree(tmp_export, ignore_errors=True)

    for item in commits:
        tag = item["tag"]
        sw = int(item.get("send_workers", 0))
        modes = item.get("modes") or ["plain", "d7"]
        norm_sh = (
            "set -euo pipefail\n"
            f'cd "/mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-{tag}"\n'
            'python3 -c "from pathlib import Path; [p.write_bytes(p.read_bytes().replace(b\'\\r\\n\', b\'\\n\')) for p in Path(\'.\').rglob(\'*\') if p.is_file() and p.suffix in {\'.sh\',\'.py\',\'.hpp\',\'.cpp\',\'.asc\',\'.h\'} and \'.build\' not in p.parts and b\'\\r\\n\' in p.read_bytes()]"\n'
        )
        nb64 = base64.b64encode(norm_sh.encode("utf-8")).decode("ascii")
        ma_exec(ma_script, job_file, build_worker, f"echo {nb64} | base64 -d | bash -s", timeout=60)
        for m in modes:
            build_sh = (
                "set -euo pipefail\n"
                f"export TILEXR_PREFIX={sdk_prefix}\n"
                "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
                f"export COMBINE_SEND_WORKERS={sw}\n"
                "export COMBINE_SLICE_CHANNELS=0\n"
                f"export PYTHONPYCACHEPREFIX=/tmp/tilexr/{user}/pycache\n"
                'mkdir -p "$PYTHONPYCACHEPREFIX"\n'
                f'cd "/mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-{tag}"\n'
                f'python3 tests/megamoe_pooled/run_combine_profile.py build --mode "{m}" >/dev/null\n'
                f'echo "BUILD_JSON {tag} {m} $(tr -d \'\\n \' < .build/pooled_combine_profile/{m}/build.json)"\n'
            )
            b64 = base64.b64encode(build_sh.encode("utf-8")).decode("ascii")
            rc_b, data_b = ma_exec(ma_script, job_file, build_worker, f"echo {b64} | base64 -d | bash -s", timeout=110)
            w0 = data_b["workers"][0] if isinstance(data_b, dict) and data_b.get("workers") else data_b
            if rc_b != 0 or not (isinstance(w0, dict) and w0.get("ok")):
                err_txt = (w0.get("stderr") or "") if isinstance(w0, dict) else str(w0)
                err_lines = [ln for ln in err_txt.splitlines() if re.search(r"error:|undefined symbol|ld\.lld|fatal", ln, re.I)]
                summary_err = "\n".join(err_lines[:30]) if err_lines else err_txt[-2000:]
                sys.stderr.write(json.dumps({"build_err": {f"{tag}:{m}": summary_err}}, ensure_ascii=False)[:2600])
                return 1
            for line in (w0.get("stdout") or "").splitlines():
                if line.startswith("BUILD_JSON "):
                    _, rtag, rmode, js = line.split(" ", 3)
                    out["built"].setdefault(rtag, {})[rmode] = json.loads(js)["hashes"]

    # Refresh NFS metadata cache on worker-1..3
    ref_paths = " ".join(
        f"/mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-{item['tag']}/.build/pooled_combine_profile/{m}"
        for item in commits
        for m in (item.get("modes") or ["plain", "d7"])
    )
    rc_ref, _ = ma_exec(ma_script, job_file, cache_workers, f"ls {ref_paths} >/dev/null && echo CACHE_OK", timeout=60)
    out["cache_refresh_rc"] = rc_ref
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def run_commit(args, ma_script):
    job_file = Path(args["job_file"])
    user = args["user"]
    tag = args["tag"]
    run_label = args.get("run_label") or tag
    intra_urma = args.get("intra_urma", None)
    qp_ports = args.get("qp_ports", None)
    send_workers = int(args.get("send_workers", 0))
    default_aivs = int(args.get("aivs", 16))
    run_matrix = args.get("run_matrix")
    if not run_matrix:
        run_matrix = [{"mode": m, "aivs": default_aivs} for m in (args.get("modes") or ["plain", "d7"])]
    commit = args["commit"]
    sdk_prefix = args["sdk_prefix"]
    master_ip = args["master_ip"]
    worker_ips = args["worker_ips"]
    base_port = int(args.get("base_port", 29930))
    pause_train_flag = bool(args.get("pause_train", False))
    restore_train_flag = bool(args.get("restore_train", False))
    train_dir = args["train_dir"]
    train_py = args["train_py"]
    workers_str = args.get("workers") or "worker-0,worker-1,worker-2,worker-3"
    lead_worker = workers_str.split(",")[0]

    # 1. Check active colleague NPU processes (anything on NPU other than train.py)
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
        "        if 'synthetic-training-20261221T022447Z/train.py' not in c and 'train.py' not in c:\n"
        "            other.append(f'dev{dev}:{pid}:{c[:80]}')\n"
        "            break\n"
        "    if other: break\n"
        "if other: print(' | '.join(other))\n"
    )
    cb64 = base64.b64encode(check_py.encode("utf-8")).decode("ascii")
    _, data_c = ma_exec(ma_script, job_file, workers_str, f"echo {cb64} | base64 -d | python3 -", timeout=45)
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

        nnodes = len(worker_ips)
        cases = "\n".join(f"  {ip}) NODE_RANK={idx} ;;" for idx, ip in enumerate(worker_ips))
        extra_env = ""
        extra_arg = ""
        if intra_urma is not None:
            extra_env += f'export COMBINE_INTRA_URMA="{int(intra_urma)}"\n'
            extra_arg += f' --intra-urma {int(intra_urma)}'
        if qp_ports is not None:
            extra_env += f'export COMBINE_QP_PORTS="{qp_ports}"\n'
            extra_arg += f' --qp-ports {qp_ports}'
        helper_sh = (
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            'MODE="${1:?mode}"\n'
            f'PORT="${{2:-{base_port}}}"\n'
            f'AIVS="${{3:-{default_aivs}}}"\n'
            f'REPO="/mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-{tag}"\n'
            'cd "$REPO"\n'
            'ls "$REPO/.build/pooled_combine_profile/$MODE" >/dev/null\n'
            'IP="$(hostname -I | awk \'{print $1}\')"\n'
            'case "$IP" in\n'
            f"{cases}\n"
            '  *) echo "Unknown IP: $IP" >&2; exit 2 ;;\n'
            "esac\n"
            f'export TILEXR_PREFIX="{sdk_prefix}"\n'
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
            f'export COMBINE_SEND_WORKERS={send_workers}\n'
            "export COMBINE_SLICE_CHANNELS=0\n"
            f"{extra_env}"
            f'export PYTHONPYCACHEPREFIX="/tmp/tilexr/{user}/pycache_{run_label}"\n'
            f'export ASCEND_PROCESS_LOG_PATH="/tmp/tilexr/{user}/plog_{run_label}_${{MODE}}_a${{AIVS}}_n${{NODE_RANK}}"\n'
            "export ASCEND_SLOG_PRINT_TO_STDOUT=0\n"
            'mkdir -p "$PYTHONPYCACHEPREFIX" "$ASCEND_PROCESS_LOG_PATH"\n'
            f'python3 tests/megamoe_pooled/run_combine_profile.py run "$NODE_RANK" {master_ip} \\\n'
            f'  --nnodes {nnodes} --tokens 1024 --topk 6 --hidden 5120 --local-experts 6 --aivs "$AIVS"{extra_arg} \\\n'
            '  --mode "$MODE" --port "$PORT" --timeout 420\n'
        )
        hb64 = base64.b64encode(helper_sh.encode("utf-8")).decode("ascii")
        helper_path = f"/mnt/sfsturbo/tilexr/workspaces/{user}/scripts/run_ep32_{run_label}.sh"
        rc_w, _ = ma_exec(
            ma_script, job_file, lead_worker,
            f"mkdir -p /mnt/sfsturbo/tilexr/workspaces/{user}/scripts && echo {hb64} | base64 -d > {helper_path} && chmod +x {helper_path}",
            timeout=45,
        )
        if rc_w != 0:
            raise RuntimeError("failed to write helper script")

        results = {"tag": tag, "run_label": run_label, "send_workers": send_workers, "intra_urma": intra_urma, "qp_ports": qp_ports, "commit": commit, "blocked_by_admin": False}
        multi_aiv = len(set(int(x.get("aivs", default_aivs)) for x in run_matrix)) > 1
        for r_idx, r_item in enumerate(run_matrix):
            mode = r_item["mode"]
            aivs = int(r_item.get("aivs", default_aivs))
            r_port = int(r_item.get("port", base_port + r_idx * 4))
            r_key = f"{mode}_aiv{aivs}" if multi_aiv else mode
            rc_r, data_r = ma_exec(
                ma_script, job_file, workers_str,
                f"bash {helper_path} {mode} {r_port} {aivs}",
                timeout=480,
            )
            reports = []
            wstat = []
            for w in (data_r.get("workers") or []) if isinstance(data_r, dict) else []:
                out = w.get("stdout") or ""
                err = w.get("stderr") or ""
                m = re.search(r"Report\s+(\S+\.json)", out)
                if m:
                    reports.append(m.group(1))
                wstat.append({"name": w.get("name"), "ok": w.get("ok"), "rc": w.get("exit_code"),
                              "out": out[-350:], "err": err[-350:]})
            if rc_r != 0 or len(reports) != nnodes:
                _, diag_d = ma_exec(
                    ma_script, job_file, lead_worker,
                    f"d=$(ls -td /mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-{tag}/.build/pooled_combine_profile/node0-* 2>/dev/null | head -n1); "
                    f"echo DIR=$d; tail -n 30 $d/{mode}/*/rank_0.log $d/{mode}/occupancy.json 2>/dev/null | head -c 1400",
                    timeout=60,
                )
                diag_out = diag_d["workers"][0].get("stdout", "")[-1200:] if isinstance(diag_d, dict) and diag_d.get("workers") else str(diag_d)[-600:]
                raise RuntimeError(json.dumps({"failed_mode": r_key, "workers": wstat, "diag": diag_out}, ensure_ascii=False))

            reports.sort()
            save_sum = f"/mnt/sfsturbo/tilexr/workspaces/{user}/runs/ep{nnodes*8}_{run_label}_{r_key}_summary.json"
            sum_cmd = (
                f"cd /mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-{tag} && "
                f"mkdir -p /mnt/sfsturbo/tilexr/workspaces/{user}/runs && "
                f"python3 tests/megamoe_pooled/run_combine_profile.py summary {' '.join(reports)} | tee {save_sum}"
            )
            rc_s, data_s = ma_exec(ma_script, job_file, lead_worker, sum_cmd, timeout=90)
            sw0 = data_s["workers"][0] if isinstance(data_s, dict) and data_s.get("workers") else data_s
            if rc_s != 0 or not (isinstance(sw0, dict) and sw0.get("ok")):
                raise RuntimeError(f"summary {r_key} failed: {sw0}")
            summary_obj = json.loads(sw0["stdout"])

            if mode in ("d7", "light", "full"):
                if mode == "d7":
                    full_intervals = summary_obj.get("intervals_us", {})
                    keep_keys = [
                        k for k in full_intervals
                        if not k.startswith("data") or k.startswith(("data0.", "data1.", "data17."))
                    ]
                    summary_obj["intervals_us"] = {k: full_intervals[k] for k in keep_keys}
                    summary_obj["total_interval_keys"] = len(full_intervals)

                kname = (
                    "pooled_combine_snapshot_d7" if mode == "d7"
                    else ("pooled_combine_snapshot_light" if mode == "light" else "pooled_combine_snapshot_trace")
                )
                node0_dir = posixpath.dirname(reports[0])
                pipe_code = (
                    "import csv, json, statistics, pathlib\n"
                    f"m_dir = pathlib.Path({node0_dir!r}) / {mode!r}\n"
                    f"kname = {kname!r}\n"
                    "keep = ('task duration(us)','aiv_time(us)','aiv_total_cycles','aiv_vec_time(us)','aiv_vec_ratio',"
                    "'aiv_scalar_time(us)','aiv_scalar_ratio','aiv_mte2_time(us)','aiv_mte2_ratio',"
                    "'aiv_mte3_time(us)','aiv_mte3_ratio','aiv_icache_miss_rate')\n"
                    "def read_rank(p):\n"
                    "  rs = []\n"
                    "  for f in sorted(p.rglob('op_summary*.csv')):\n"
                    "    for raw in csv.DictReader(f.open(encoding='utf-8-sig', newline='')):\n"
                    "      row = {k.strip().lower(): (v or '').strip() for k, v in raw.items() if k}\n"
                    "      if any(row.get(c) == kname for c in ('op name','name','kernel name','op type')):\n"
                    "        rs.append((float(row.get('task start time(us)', '0') or 0), row))\n"
                    "  rs.sort(key=lambda x: x[0])\n"
                    "  return [r for _, r in rs[3:]]\n"
                    "def agg(rows):\n"
                    "  out = {}\n"
                    "  for c in keep:\n"
                    "    vals = [float(r[c]) for r in rows if r.get(c, '') not in ('', 'N/A')]\n"
                    "    if vals:\n"
                    "      out[c] = round(statistics.median(vals), 4)\n"
                    "  return {'rows': len(rows), 'pipe_median': out}\n"
                    "r0 = read_rank(m_dir / 'prof_0')\n"
                    "all8 = [r for i in range(8) for r in read_rank(m_dir / f'prof_{i}')]\n"
                    "print(json.dumps({'rank0': agg(r0), 'node0_all8': agg(all8)}))\n"
                )
                pb64 = base64.b64encode(pipe_code.encode("utf-8")).decode("ascii")
                _, pd = ma_exec(ma_script, job_file, lead_worker, f"echo {pb64} | base64 -d | python3 -", timeout=60)
                try:
                    results[f"pipe_utilization_{r_key}"] = json.loads(pd["workers"][0]["stdout"].strip())
                except Exception as exc:
                    results[f"pipe_utilization_{r_key}"] = {"parse_error": str(exc), "raw": str(pd)[:400]}

                if mode in ("d7", "light"):
                    ndirs = [posixpath.dirname(r) for r in reports]
                    eff_sw = send_workers if send_workers > 0 else 8
                    d7_code = (
                        "import collections, json, pathlib, statistics\n"
                        f"ndirs = {ndirs!r}\n"
                        f"mode = {mode!r}\n"
                        f"sw = {eff_sw}\n"
                        "grps = {'s0': collections.defaultdict(list), 's1_7': collections.defaultdict(list), 'r_ded': collections.defaultdict(list)}\n"
                        "nrecs = 0\n"
                        "for nd in ndirs:\n"
                        "  for lf in sorted((pathlib.Path(nd) / mode).glob('*/rank_*.log')):\n"
                        "    for line in lf.read_text(errors='replace').splitlines():\n"
                        "      if not line.startswith(('COMBINE_TRACE_LIGHT ', 'COMBINE_D7 ', 'COMBINE_TRACE ')):\n"
                        "        continue\n"
                        "      rec = json.loads(line.split(' ', 1)[1])\n"
                        "      if rec.get('epoch', 0) <= 3:\n"
                        "        continue\n"
                        "      nrecs += 1\n"
                        "      w = rec['worker']\n"
                        "      g = grps['s0'] if w == 0 else (grps['s1_7'] if w < sw else grps['r_ded'])\n"
                        "      t = rec['ticks']\n"
                        "      t0 = t[0]\n"
                        "      for nm, idx in (('init',1),('first_send',2),('data_done',3),('notify_done',4),('first_reduce',5),('reduce_done',6),('c_end',7),('exit',8)):\n"
                        "        if t[idx]:\n"
                        "          g[nm + '_us'].append((t[idx] - t0) / 1000.0)\n"
                        "      if t[3] and t[1]: g['send_data_us'].append((t[3] - t[1]) / 1000.0)\n"
                        "      if t[4] and t[3]: g['notify_us'].append((t[4] - t[3]) / 1000.0)\n"
                        "      if t[6] and t[5]: g['reduce_active_us'].append((t[6] - t[5]) / 1000.0)\n"
                        "      if t[7] and t[6]: g['reduce_done_to_c_end_us'].append((t[7] - t[6]) / 1000.0)\n"
                        "      if t[8] and t[7]: g['c_end_to_exit_us'].append((t[8] - t[7]) / 1000.0)\n"
                        "      if t[8] and t[6]: g['reduce_done_to_exit_us'].append((t[8] - t[6]) / 1000.0)\n"
                        "      g['reduce_tokens'].append(float(rec.get('reduce_tokens', 0)))\n"
                        "def summ(d):\n"
                        "  out = {}\n"
                        "  for k, v in sorted(d.items()):\n"
                        "    if not v: continue\n"
                        "    vs = sorted(v)\n"
                        "    p95 = vs[min(len(vs)-1, int(0.95 * (len(vs)-1)))]\n"
                        "    out[k] = {'p50': round(statistics.median(vs), 3), 'p95': round(p95, 3), 'max': round(vs[-1], 3)}\n"
                        "  return out\n"
                        "print(json.dumps({'formal_records': nrecs, 's0': summ(grps['s0']), 's1_7': summ(grps['s1_7']), 'r_ded': summ(grps['r_ded'])}))\n"
                    )
                    d7b64 = base64.b64encode(d7_code.encode("utf-8")).decode("ascii")
                    _, d7d = ma_exec(ma_script, job_file, lead_worker, f"echo {d7b64} | base64 -d | python3 -", timeout=60)
                    try:
                        results[f"d7_stages_{r_key}"] = json.loads(d7d["workers"][0]["stdout"].strip())
                    except Exception as exc:
                        results[f"d7_stages_{r_key}"] = {"parse_error": str(exc), "raw": str(d7d)[:400]}

                if mode == "full":
                    ndirs = [posixpath.dirname(r) for r in reports]
                    eff_sw = send_workers if send_workers > 0 else 8
                    full_save = f"/mnt/sfsturbo/tilexr/workspaces/{user}/runs/ep{nnodes*8}_{run_label}_{r_key}_52metrics.json"
                    f52_code = (
                        "import collections, json, pathlib, statistics\n"
                        f"ndirs = {ndirs!r}\n"
                        f"sw = {eff_sw}\n"
                        "work_names = ('send_submit', 'queue_service', 'mte_drain', 'reduce_call')\n"
                        "send_vals = collections.defaultdict(list)\n"
                        "red_vals = collections.defaultdict(list)\n"
                        "nrecs = 0\n"
                        "for nd in ndirs:\n"
                        "  for lf in sorted((pathlib.Path(nd) / 'full').glob('*/rank_*.log')):\n"
                        "    for line in lf.read_text(errors='replace').splitlines():\n"
                        "      if not line.startswith('COMBINE_TRACE '):\n"
                        "        continue\n"
                        "      rec = json.loads(line.split(' ', 1)[1])\n"
                        "      if rec.get('epoch', 0) <= 3:\n"
                        "        continue\n"
                        "      nrecs += 1\n"
                        "      tgt = send_vals if rec['worker'] < sw else red_vals\n"
                        "      t = rec['ticks']\n"
                        "      tgt['stage.total_us'].append((t[8] - t[0]) / 1000.0)\n"
                        "      tgt['stage.init_us'].append((t[1] - t[0]) / 1000.0)\n"
                        "      if rec['worker'] < sw:\n"
                        "        tgt['stage.send_data_us'].append((t[3] - t[1]) / 1000.0)\n"
                        "        tgt['stage.notify_us'].append((t[4] - t[3]) / 1000.0)\n"
                        "      if rec.get('reduce_tokens', 0) > 0 and t[5] and t[6]:\n"
                        "        tgt['stage.reduce_active_us'].append((t[6] - t[5]) / 1000.0)\n"
                        "      for nm, v in zip(work_names, rec.get('work', [])):\n"
                        "        tgt['work.' + nm + '_us'].append(v / 1000.0)\n"
                        "      for grp in ('detail', 'progress', 'diagnostics'):\n"
                        "        for k, v in rec.get(grp, {}).items():\n"
                        "          if k.endswith('_tick'):\n"
                        "            continue\n"
                        "          if k.endswith('_ticks'):\n"
                        "            tgt[grp + '.' + k[:-6] + '_us'].append(v / 1000.0)\n"
                        "          else:\n"
                        "            tgt[grp + '.' + k].append(float(v))\n"
                        "def summ(d):\n"
                        "  return {k: round(statistics.median(v), 3) for k, v in sorted(d.items()) if v}\n"
                        "res = {'formal_records': nrecs, 'send_workers': sw, 'send_p50': summ(send_vals), 'reduce_p50': summ(red_vals)}\n"
                        f"pathlib.Path({full_save!r}).write_text(json.dumps(res, indent=2) + '\\n')\n"
                        "compact_keys = (\n"
                        "  'stage.total_us','stage.init_us','stage.send_data_us','stage.notify_us','stage.reduce_active_us',\n"
                        "  'work.send_submit_us','work.queue_service_us','work.mte_drain_us','work.reduce_call_us',\n"
                        "  'diagnostics.mte_send_us','diagnostics.urma_send_us','diagnostics.data_doorbells','diagnostics.data_wqes',\n"
                        "  'diagnostics.inner_polls','diagnostics.inner_cqes','diagnostics.window_drains','diagnostics.wait_drains','diagnostics.pressure_drains',\n"
                        "  'detail.row_metadata_us','detail.slot_scan_us','detail.stop_poll_us','detail.local_stop_us','detail.cq_poll_count','detail.cq_retired_count','detail.row_batches','detail.slot_scan_count',\n"
                        "  'progress.stop_step','progress.stop_segment','progress.stop_ack','progress.stop_free','progress.stop_notify','progress.stop_reduce','progress.stop_finish','progress.reduce_stop_us','progress.peak_pending','progress.nonempty_drains'\n"
                        ")\n"
                        "print(json.dumps({'formal_records': nrecs, 'saved': " + repr(full_save) + ", 'send_p50': {k: res['send_p50'][k] for k in compact_keys if k in res['send_p50']}, 'reduce_p50': {k: res['reduce_p50'][k] for k in compact_keys if k in res['reduce_p50']}}))\n"
                    )
                    fb64 = base64.b64encode(f52_code.encode("utf-8")).decode("ascii")
                    _, fd = ma_exec(ma_script, job_file, lead_worker, f"echo {fb64} | base64 -d | python3 -", timeout=60)
                    try:
                        results[f"full_52metrics_{r_key}"] = json.loads(fd["workers"][0]["stdout"].strip())
                    except Exception as exc:
                        results[f"full_52metrics_{r_key}"] = {"parse_error": str(exc), "raw": str(fd)[:400]}

            results[r_key] = {"aivs": aivs, "mode": mode, "reports": reports, "summary_path": save_sum, "summary": summary_obj}
            _, post_dc = ma_exec(ma_script, job_file, workers_str, f"echo {cb64} | base64 -d | python3 -", timeout=45)
            post_other = [{"name": w.get("name"), "procs": (w.get("stdout") or "").strip()[:300]} for w in (post_dc.get("workers") or []) if isinstance(post_dc, dict) and (w.get("stdout") or "").strip()]
            if post_other:
                results[r_key]["contaminated"] = True
                results[r_key]["post_other_npu"] = post_other
                results["contaminated"] = True
                break

        if restore_train_flag and not results.get("contaminated"):
            relaunch_done = restore_train_exact(ma_script, job_file, workers_str, train_dir, train_py)
            results["train_restore"] = relaunch_done

        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        if relaunch_done is None and bool(args.get("restore_on_error", pause_train_flag or restore_train_flag)):
            relaunch_done = restore_train_exact(ma_script, job_file, workers_str, train_dir, train_py)
        sys.stderr.write(json.dumps({"error": str(exc)[:2200], "train_restore": relaunch_done}, ensure_ascii=False)[:2800])
        return 1


def check_build(args, ma_script):
    job_file = Path(args["job_file"])
    user = args["user"]
    tag = args["tag"]
    build_worker = args.get("build_worker") or "worker-8"
    workers_str = args.get("workers") or "worker-4,worker-5,worker-6,worker-7,worker-12,worker-13,worker-14,worker-15"
    cmd = (
        f"REPO=/mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-{tag}; "
        "echo EXISTS=$(test -d \"$REPO\" && echo 1 || echo 0); "
        "for m in plain full; do "
        "  f=\"$REPO/.build/pooled_combine_profile/$m/build.json\"; "
        "  if [ -f \"$f\" ]; then echo BUILD_$m=$(tr -d '\\n ' < \"$f\"); else echo BUILD_$m=MISSING; fi; "
        "done; "
        "echo PROCS=$(ps -eo pid,args | grep -E 'bisheng|run_combine_profile|combine_distributed' | grep -v grep | head -c 400)"
    )
    rc, d = ma_exec(ma_script, job_file, build_worker, cmd, timeout=45)
    check_py = (
        "import re, subprocess\n"
        "other = []\n"
        "train = 0\n"
        "for dev in range(8):\n"
        "    out = subprocess.check_output(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)], text=True)\n"
        "    for pid in re.findall('Process id:([0-9]+)', out):\n"
        "        try:\n"
        "            c = open(f'/proc/{pid}/cmdline', 'rb').read().replace(bytes([0]), b' ').decode('utf-8', 'replace').strip()\n"
        "        except Exception:\n"
        "            c = '?'\n"
        "        if 'train.py' in c:\n"
        "            train += 1\n"
        "        else:\n"
        "            other.append(f'dev{dev}:{pid}:{c[:70]}')\n"
        "print(f'train={train} other={len(other)} ' + ' | '.join(other[:3]))\n"
    )
    cb64 = base64.b64encode(check_py.encode("utf-8")).decode("ascii")
    _, dp = ma_exec(ma_script, job_file, workers_str, f"echo {cb64} | base64 -d | python3 -", timeout=45)
    occ = {w.get("name"): (w.get("stdout") or "").strip() for w in (dp.get("workers") or []) if isinstance(dp, dict)}
    w0 = d["workers"][0] if isinstance(d, dict) and d.get("workers") else d
    print(json.dumps({"rc": rc, "build_check": (w0.get("stdout") or "").strip() if isinstance(w0, dict) else str(w0), "occupancy": occ}, ensure_ascii=False, indent=2))
    return 0


def setup_job(args, ma_script):
    job_file = Path(args["job_file"])
    job_file.parent.mkdir(parents=True, exist_ok=True)
    job_text = args["job_text"]
    # Inherit key-pair line from previous job_file if present and missing in new job_text
    prev_job = args.get("inherit_key_from")
    inherited_key_line = None
    if prev_job and Path(prev_job).exists() and "密钥" not in job_text and "Key Pair" not in job_text:
        prev_lines = Path(prev_job).read_text(encoding="utf-8", errors="replace").splitlines()
        for idx, ln in enumerate(prev_lines):
            if "密钥" in ln or "Key Pair" in ln or "key_pair" in ln.lower():
                block = [ln]
                if idx + 1 < len(prev_lines) and prev_lines[idx + 1].strip():
                    block.append(prev_lines[idx + 1])
                inherited_key_line = "\n".join(block)
                job_text = job_text.rstrip() + "\n" + inherited_key_line + "\n"
                break
    job_file.write_text(job_text, encoding="utf-8")

    # 1. Run connect to discover SSH endpoints, NPU counts, and shared NFS mounts
    p_conn = run_cmd(
        [sys.executable, str(ma_script), "connect", "--input", str(job_file), "--json"],
        timeout=180,
    )
    raw_conn = p_conn.stdout.strip()
    try:
        conn_obj = json.loads(raw_conn) if raw_conn.startswith("{") else {"raw": raw_conn[-1200:], "err": p_conn.stderr[-800:]}
    except Exception:
        conn_obj = {"raw": raw_conn[-1200:], "err": p_conn.stderr[-800:]}

    workers_list = []
    if isinstance(conn_obj, dict) and isinstance(conn_obj.get("workers"), list):
        workers_list = [w.get("name") for w in conn_obj["workers"] if w.get("ok") and w.get("name")]

    probe_summary = {}
    if workers_list:
        sdk_prefix = args.get("sdk_prefix") or ""
        probe_py = (
            "import json, os, re, socket, subprocess, glob\n"
            "ip = subprocess.check_output(['bash', '-lc', \"hostname -I | awk '{print $1}'\"], text=True).strip()\n"
            "load1 = open('/proc/loadavg').read().split()[0]\n"
            "dav = len(glob.glob('/dev/davinci[0-9]*'))\n"
            "cann = os.path.exists('/usr/local/Ascend/cann-9.2.2/set_env.sh')\n"
            "sfs = os.path.isdir('/mnt/sfsturbo/tilexr')\n"
            f"sdk = os.path.isdir({sdk_prefix!r}) if {sdk_prefix!r} else False\n"
            "sp = ''\n"
            "try:\n"
            "  bo = subprocess.check_output(['npu-smi', 'info', '-t', 'board', '-i', '0'], text=True, timeout=6)\n"
            "  hits = [l.strip() for l in bo.splitlines() if re.search('Super|Pod|Server|Chassis|Board|Slot', l, re.I)]\n"
            "  sp = ' ; '.join(hits[:4])\n"
            "except Exception as e:\n"
            "  sp = f'err:{e}'\n"
            "train_n = 0\n"
            "other = []\n"
            "for dev in range(8):\n"
            "  try:\n"
            "    out = subprocess.check_output(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)], text=True, timeout=6)\n"
            "    for pid in re.findall('Process id:([0-9]+)', out):\n"
            "      try:\n"
            "        c = open(f'/proc/{pid}/cmdline', 'rb').read().replace(bytes([0]), b' ').decode('utf-8', 'replace').strip()\n"
            "      except Exception:\n"
            "        c = '?'\n"
            "      if 'train.py' in c:\n"
            "        train_n += 1\n"
            "      else:\n"
            "        other.append(f'dev{dev}:{pid}:{c[:70]}')\n"
            "  except Exception:\n"
            "    pass\n"
            "print(json.dumps({'host': socket.gethostname(), 'ip': ip, 'load1': load1, 'dav': dav, 'cann': cann, 'sfs': sfs, 'sdk': sdk, 'board': sp, 'train_n': train_n, 'other_npu': other[:3]}))\n"
        )
        pb64 = base64.b64encode(probe_py.encode("utf-8")).decode("ascii")
        rc_p, data_p = ma_exec(ma_script, job_file, ",".join(workers_list), f"echo {pb64} | base64 -d | python3 -", timeout=60)
        for w in (data_p.get("workers") or []) if isinstance(data_p, dict) else []:
            name = w.get("name")
            out = (w.get("stdout") or "").strip()
            try:
                probe_summary[name] = json.loads(out.splitlines()[-1]) if out else {"ok": False, "err": (w.get("stderr") or "")[-200:]}
            except Exception:
                probe_summary[name] = {"raw": out[-200:], "err": (w.get("stderr") or "")[-200:]}

    compact_conn = []
    if isinstance(conn_obj, dict) and isinstance(conn_obj.get("workers"), list):
        for w in conn_obj["workers"]:
            compact_conn.append({
                "name": w.get("name"),
                "ok": w.get("ok"),
                "ip": w.get("ip"),
                "ssh_target": w.get("ssh_target"),
                "ssh_port": w.get("ssh_port"),
                "discovery": w.get("discovery"),
                "npu_count": w.get("npu_count"),
                "nfs": w.get("shared_nfs_mounts"),
                "err": (w.get("error") or w.get("stderr") or "")[:160] if not w.get("ok") else None,
            })
    res_payload = json.dumps({
        "job_file": str(job_file),
        "inherited_key": bool(inherited_key_line),
        "connect_rc": p_conn.returncode,
        "connected_ok": len(workers_list),
        "connect_workers": compact_conn if compact_conn else conn_obj,
        "probe": probe_summary,
    }, ensure_ascii=False, indent=2)
    if p_conn.returncode != 0:
        sys.stderr.write(res_payload[:2800])
        return 1
    print(res_payload)
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    ma_script = find_ma_script()
    action = args["action"]
    if action == "setup_job":
        return setup_job(args, ma_script)
    if action == "diag_ssh":
        ssh_dir = Path.home() / ".ssh"
        key_names = sorted(p.name for p in ssh_dir.iterdir() if p.is_file() and not p.name.endswith(".pub") and p.name not in ("known_hosts", "known_hosts.old", "config")) if ssh_dir.exists() else []
        prev_key = None
        prev_job = args.get("prev_job")
        if prev_job and Path(prev_job).exists():
            lines = Path(prev_job).read_text(encoding="utf-8", errors="replace").splitlines()
            for i, ln in enumerate(lines):
                if "密钥" in ln or "Key Pair" in ln:
                    prev_key = (ln + " / " + (lines[i + 1] if i + 1 < len(lines) else "")).strip()
                    break
        print(json.dumps({"ssh_key_files": key_names, "prev_job_key_line": prev_key}, ensure_ascii=False, indent=2))
        return 0
    if action == "build_all":
        return build_all(args, ma_script)
    if action == "diag_build":
        repo = f"/mnt/sfsturbo/tilexr/workspaces/{args['user']}/repos/DeepGEMM-Ascend-{args['tag']}"
        mode = args.get("mode", "plain")
        cmd = (
            f"source /usr/local/Ascend/cann-9.2.2/set_env.sh && export TILEXR_PREFIX={args['sdk_prefix']} && "
            f"cd {repo} && python3 tests/megamoe_pooled/run_combine_profile.py build --mode {mode} 2>&1 | "
            "grep -E -C 1 'error:|undefined symbol|ld\\.lld|fatal' | head -n 45 || true"
        )
        rc, d = ma_exec(ma_script, Path(args["job_file"]), args.get("build_worker", "worker-0"), cmd, timeout=110)
        w0 = d["workers"][0] if isinstance(d, dict) and d.get("workers") else d
        print((w0.get("stdout") or "").strip()[:4000] if isinstance(w0, dict) else str(w0)[:2000])
        return 0
    if action == "diag_run":
        repo = f"/mnt/sfsturbo/tilexr/workspaces/{args['user']}/repos/DeepGEMM-Ascend-{args['tag']}"
        mode = args.get("mode", "plain")
        diag_py = (
            "import json, pathlib\n"
            f"root = pathlib.Path({repo!r}) / '.build/pooled_combine_profile'\n"
            f"mode = {mode!r}\n"
            "dirs = sorted([d for d in root.glob('node*-*') if (d / mode).is_dir()], key=lambda x: x.stat().st_mtime, reverse=True)[:8]\n"
            "fails, occs, tails = [], {}, {}\n"
            "for d in sorted(dirs, key=lambda x: x.name):\n"
            "  of = d / mode / 'occupancy.json'\n"
            "  if of.exists():\n"
            "    try: occs[d.name] = json.loads(of.read_text()).get('summary')\n"
            "    except Exception as e: occs[d.name] = str(e)\n"
            "  for lf in sorted((d / mode).glob('*/rank_*.log')):\n"
            "    txt = lf.read_text(errors='replace')\n"
            "    for ln in txt.splitlines():\n"
            "      if any(k in ln for k in ('POOLED_COMBINE_FAIL', 'incorrect', 'mismatch', 'ERROR')):\n"
            "        fails.append(f'{d.name}/{lf.name}: {ln[:220]}')\n"
            "    if lf.name == 'rank_0.log':\n"
            "      tails[d.name] = [l for l in txt.splitlines() if 'ROUND_PASS' in l or 'PASS' in l or 'FAIL' in l or 'COMBINE_HOST' in l][-8:]\n"
            "print(json.dumps({'dirs': [d.name for d in dirs], 'fails': fails[:25], 'rank0_tail': tails, 'occ': occs}, indent=2))\n"
        )
        b64 = base64.b64encode(diag_py.encode()).decode()
        rc, d = ma_exec(ma_script, Path(args["job_file"]), args.get("worker", "worker-4"), f"echo {b64} | base64 -d | python3 -", timeout=60)
        w0 = d["workers"][0] if isinstance(d, dict) and d.get("workers") else d
        print((w0.get("stdout") or "").strip()[:12000] if isinstance(w0, dict) else str(w0)[:2000])
        return 0
    if action == "diag_ps":
        cmd = "ps -eo pid,ppid,etime,args | grep -E 'python|capture|train|deepep|combine|loop|watch|cron|sh ' | grep -v grep | head -n 40"
        rc, d = ma_exec(ma_script, Path(args["job_file"]), args.get("workers", "worker-0,worker-4,worker-8,worker-12"), cmd, timeout=45)
        out = {w.get("name"): (w.get("stdout") or "").strip()[:1500] for w in (d.get("workers") or []) if isinstance(d, dict)}
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if action == "check_build":
        return check_build(args, ma_script)
    if action == "cat_remote":
        rc, d = ma_exec(ma_script, Path(args["job_file"]), args.get("worker") or "worker-8", f"cat {args['path']}", timeout=30)
        w0 = d["workers"][0] if isinstance(d, dict) and d.get("workers") else d
        print((w0.get("stdout") or "").strip() if isinstance(w0, dict) else str(w0))
        return 0 if rc == 0 else 1
    if action == "inspect_occ":
        occ_py = (
            "import json, pathlib\n"
            f"d = json.loads(pathlib.Path({args['path']!r}).read_text())\n"
            "inv = [s for s in d.get('samples', []) if not s.get('valid', True) or s.get('unexpected') or s.get('errors')]\n"
            "print(json.dumps({'keys': list(d.keys()), 'valid': d.get('valid'), 'reason': d.get('reason'), 'summary': d.get('summary'), 'n_samples': len(d.get('samples', [])), 'n_inv': len(inv), 'inv_head': inv[:3]}, indent=2))\n"
        )
        b64 = base64.b64encode(occ_py.encode()).decode()
        rc, d = ma_exec(ma_script, Path(args["job_file"]), args.get("worker") or "worker-8", f"echo {b64} | base64 -d | python3 -", timeout=30)
        w0 = d["workers"][0] if isinstance(d, dict) and d.get("workers") else d
        print((w0.get("stdout") or "").strip() if isinstance(w0, dict) else str(w0))
        return 0 if rc == 0 else 1
    if action == "parse_light_reports":
        ndirs = [posixpath.dirname(r) for r in args["reports"]]
        mode = args.get("mode", "light")
        eff_sw = int(args.get("send_workers", 8)) or 8
        parse_code = (
            "import collections, json, pathlib, statistics\n"
            f"ndirs = {ndirs!r}\n"
            f"mode = {mode!r}\n"
            f"sw = {eff_sw}\n"
            "grps = {'s0': collections.defaultdict(list), 's1_7': collections.defaultdict(list), 'r_ded': collections.defaultdict(list)}\n"
            "by_re = collections.defaultdict(lambda: {'s0': [], 's1_7': [], 'r_ded': []})\n"
            "nrecs = 0\n"
            "for nd in ndirs:\n"
            "  for lf in sorted((pathlib.Path(nd) / mode).glob('*/rank_*.log')):\n"
            "    for line in lf.read_text(errors='replace').splitlines():\n"
            "      if not line.startswith(('COMBINE_TRACE_LIGHT ', 'COMBINE_D7 ', 'COMBINE_TRACE ')):\n"
            "        continue\n"
            "      rec = json.loads(line.split(' ', 1)[1])\n"
            "      if rec.get('epoch', 0) <= 3:\n"
            "        continue\n"
            "      nrecs += 1\n"
            "      w = rec['worker']\n"
            "      role = 's0' if w == 0 else ('s1_7' if w < sw else 'r_ded')\n"
            "      g = grps[role]\n"
            "      t = rec['ticks']\n"
            "      t0 = t[0]\n"
            "      for nm, idx in (('init',1),('first_send',2),('data_done',3),('notify_done',4),('first_reduce',5),('reduce_done',6),('c_end',7),('exit',8)):\n"
            "        if t[idx]:\n"
            "          g[nm + '_us'].append((t[idx] - t0) / 1000.0)\n"
            "      if t[3] and t[1]: g['send_data_us'].append((t[3] - t[1]) / 1000.0)\n"
            "      if t[4] and t[3]: g['notify_us'].append((t[4] - t[3]) / 1000.0)\n"
            "      if t[6] and t[5]: g['reduce_active_us'].append((t[6] - t[5]) / 1000.0)\n"
            "      if t[7] and t[6]: g['reduce_done_to_c_end_us'].append((t[7] - t[6]) / 1000.0)\n"
            "      if t[8] and t[7]: g['c_end_to_exit_us'].append((t[8] - t[7]) / 1000.0)\n"
            "      if t[6] and t[3]: g['data_done_to_reduce_done_us'].append((t[6] - t[3]) / 1000.0)\n"
            "      g['reduce_tokens'].append(float(rec.get('reduce_tokens', 0)))\n"
            "      by_re[(rec['rank'], rec['epoch'])][role].append(t)\n"
            "per_rank_epoch = collections.defaultdict(list)\n"
            "for (rk, ep), roles in by_re.items():\n"
            "  if not roles['s0'] or not roles['s1_7'] or not roles['r_ded']:\n"
            "    continue\n"
            "  t0 = min(t[0] for r in roles.values() for t in r)\n"
            "  per_rank_epoch['s0_data_done_us'].append((roles['s0'][0][3] - t0) / 1000.0)\n"
            "  per_rank_epoch['send_max_data_done_us'].append((max(t[3] for t in roles['s0'] + roles['s1_7']) - t0) / 1000.0)\n"
            "  per_rank_epoch['s1_7_max_reduce_done_us'].append((max(t[6] for t in roles['s1_7'] if t[6]) - t0) / 1000.0)\n"
            "  per_rank_epoch['r_ded_min_first_reduce_us'].append((min(t[5] for t in roles['r_ded'] if t[5]) - t0) / 1000.0)\n"
            "  per_rank_epoch['r_ded_max_reduce_done_us'].append((max(t[6] for t in roles['r_ded'] if t[6]) - t0) / 1000.0)\n"
            "  per_rank_epoch['s0_c_end_us'].append((roles['s0'][0][7] - t0) / 1000.0)\n"
            "  per_rank_epoch['max_exit_us'].append((max(t[8] for r in roles.values() for t in r) - t0) / 1000.0)\n"
            "  per_rank_epoch['r_ded_minus_s1_7_done_us'].append((max(t[6] for t in roles['r_ded'] if t[6]) - max(t[6] for t in roles['s1_7'] if t[6])) / 1000.0)\n"
            "def summ(d):\n"
            "  out = {}\n"
            "  for k, v in sorted(d.items()):\n"
            "    if not v: continue\n"
            "    vs = sorted(v)\n"
            "    p95 = vs[min(len(vs)-1, int(0.95 * (len(vs)-1)))]\n"
            "    out[k] = {'p50': round(statistics.median(vs), 3), 'p95': round(p95, 3), 'max': round(vs[-1], 3)}\n"
            "  return out\n"
            "print(json.dumps({'formal_records': nrecs, 'rank_epochs': len(by_re), 's0': summ(grps['s0']), 's1_7': summ(grps['s1_7']), 'r_ded': summ(grps['r_ded']), 'per_rank_epoch': summ(per_rank_epoch)}, indent=2))\n"
        )
        pb64 = base64.b64encode(parse_code.encode("utf-8")).decode("ascii")
        rc, d = ma_exec(ma_script, Path(args["job_file"]), args.get("worker") or "worker-4", f"echo {pb64} | base64 -d | python3 -", timeout=60)
        w0 = d["workers"][0] if isinstance(d, dict) and d.get("workers") else d
        print((w0.get("stdout") or "").strip() if isinstance(w0, dict) else str(w0))
        return 0 if rc == 0 else 1
    if action == "run_commit":
        return run_commit(args, ma_script)
    if action == "restore_train":
        res = restore_train_exact(
            ma_script, Path(args["job_file"]), args.get("workers") or "worker-0,worker-1,worker-2,worker-3",
            args["train_dir"], args["train_py"],
        )
        print(json.dumps({"train_restore": res}, ensure_ascii=False, indent=2))
        return 0
    raise ValueError(f"unknown action: {action}")


if __name__ == "__main__":
    sys.exit(main())
