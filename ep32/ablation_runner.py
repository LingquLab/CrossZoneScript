#!/usr/bin/env python3
"""Build and run incremental EP32 BS1024 E6 Combine-only (plain + d7) ablations."""
import argparse
import base64
import json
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


def build_all(args, ma_script):
    job_file = Path(args["job_file"])
    user = args["user"]
    green_repo = Path(args["green_repo"])
    sdk_prefix = args["sdk_prefix"]
    commits = args["commits"]

    r_fetch = run_cmd(["git", "-C", str(green_repo), "fetch", "origin", "codex/megamoe-pooled-combine"], timeout=120)
    if r_fetch.returncode != 0:
        sys.stderr.write("git fetch failed: " + (r_fetch.stdout + r_fetch.stderr)[-1000:])
        return 1

    out = {"uploaded": {}, "built": {}}
    for item in commits:
        tag = item["tag"]
        commit = item["commit"]
        for gcmd in (
            ["git", "-C", str(green_repo), "checkout", "--force", "--detach", commit],
            ["git", "-C", str(green_repo), "reset", "--hard", commit],
            ["git", "-C", str(green_repo), "clean", "-fd"],
        ):
            r = run_cmd(gcmd, timeout=60)
            if r.returncode != 0:
                sys.stderr.write(f"git reset {tag} failed: " + r.stderr[-800:])
                return 1
        dest = f"/mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-{tag}"
        p_up = run_cmd(
            [sys.executable, str(ma_script), "upload", "--input", str(job_file),
             "--src", str(green_repo), "--dest", dest, "--kind", "repo", "--user", user, "--json", "--timeout", "300"],
            timeout=330,
        )
        if p_up.returncode != 0:
            sys.stderr.write(f"upload {tag} failed: " + (p_up.stdout + p_up.stderr)[-1200:])
            return 1
        up_json = json.loads(p_up.stdout) if p_up.stdout.strip().startswith("{") else p_up.stdout[-400:]
        out["uploaded"][tag] = {"commit": commit, "dest": dest, "elapsed_s": up_json.get("elapsed_s") if isinstance(up_json, dict) else None}

    for item in commits:
        tag = item["tag"]
        build_sh = (
            "set -euo pipefail\n"
            f"export TILEXR_PREFIX={sdk_prefix}\n"
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
            "export COMBINE_SEND_WORKERS=0\n"
            "export COMBINE_SLICE_CHANNELS=0\n"
            f"export PYTHONPYCACHEPREFIX=/tmp/tilexr/{user}/pycache\n"
            'mkdir -p "$PYTHONPYCACHEPREFIX"\n'
            f'REPO="/mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-{tag}"\n'
            'cd "$REPO"\n'
            'python3 -c "from pathlib import Path; [p.write_bytes(p.read_bytes().replace(b\'\\r\\n\', b\'\\n\')) for p in Path(\'.\').rglob(\'*\') if p.is_file() and p.suffix in {\'.sh\',\'.py\',\'.hpp\',\'.cpp\',\'.asc\',\'.h\'} and \'.build\' not in p.parts and b\'\\r\\n\' in p.read_bytes()]"\n'
            'for m in plain d7; do\n'
            '  python3 tests/megamoe_pooled/run_combine_profile.py build --mode "$m" >/dev/null\n'
            f'  echo "BUILD_JSON {tag} $m $(tr -d \'\\n \' < .build/pooled_combine_profile/$m/build.json)"\n'
            'done\n'
        )
        b64 = base64.b64encode(build_sh.encode("utf-8")).decode("ascii")
        rc_b, data_b = ma_exec(ma_script, job_file, "worker-0", f"echo {b64} | base64 -d | bash -s", timeout=110)
        w0 = data_b["workers"][0] if isinstance(data_b, dict) and data_b.get("workers") else data_b
        if rc_b != 0 or not (isinstance(w0, dict) and w0.get("ok")):
            sys.stderr.write(json.dumps({"build_err": {tag: w0}}, ensure_ascii=False)[-2600:])
            return 1
        for line in (w0.get("stdout") or "").splitlines():
            if line.startswith("BUILD_JSON "):
                _, rtag, mode, js = line.split(" ", 3)
                out["built"].setdefault(rtag, {})[mode] = json.loads(js)["hashes"]

    # Refresh NFS metadata cache on worker-1..3
    ref_paths = " ".join(
        f"/mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-{item['tag']}/.build/pooled_combine_profile/{{plain,d7}}"
        for item in commits
    )
    rc_ref, _ = ma_exec(ma_script, job_file, "worker-1,worker-2,worker-3", f"ls {ref_paths} >/dev/null && echo CACHE_OK", timeout=60)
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
    commit = args["commit"]
    sdk_prefix = args["sdk_prefix"]
    master_ip = args["master_ip"]
    worker_ips = args["worker_ips"]
    base_port = int(args.get("base_port", 29930))
    pause_train_flag = bool(args.get("pause_train", False))
    restore_train_flag = bool(args.get("restore_train", False))
    train_dir = args["train_dir"]
    train_py = args["train_py"]
    workers_str = "worker-0,worker-1,worker-2,worker-3"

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
        "        if 'synthetic-training-20261221T022447Z/train.py' not in c:\n"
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
            "export COMBINE_SEND_WORKERS=0\n"
            "export COMBINE_SLICE_CHANNELS=0\n"
            f"{extra_env}"
            f'export PYTHONPYCACHEPREFIX="/tmp/tilexr/{user}/pycache_{run_label}"\n'
            f'export ASCEND_PROCESS_LOG_PATH="/tmp/tilexr/{user}/plog_{run_label}_${{MODE}}_n${{NODE_RANK}}"\n'
            "export ASCEND_SLOG_PRINT_TO_STDOUT=0\n"
            'mkdir -p "$PYTHONPYCACHEPREFIX" "$ASCEND_PROCESS_LOG_PATH"\n'
            f'python3 tests/megamoe_pooled/run_combine_profile.py run "$NODE_RANK" {master_ip} \\\n'
            f'  --nnodes 4 --tokens 1024 --topk 6 --hidden 5120 --local-experts 6 --aivs 16{extra_arg} \\\n'
            '  --mode "$MODE" --port "$PORT" --timeout 420\n'
        )
        hb64 = base64.b64encode(helper_sh.encode("utf-8")).decode("ascii")
        helper_path = f"/mnt/sfsturbo/tilexr/workspaces/{user}/scripts/run_ep32_{run_label}.sh"
        rc_w, _ = ma_exec(
            ma_script, job_file, "worker-0",
            f"mkdir -p /mnt/sfsturbo/tilexr/workspaces/{user}/scripts && echo {hb64} | base64 -d > {helper_path} && chmod +x {helper_path}",
            timeout=45,
        )
        if rc_w != 0:
            raise RuntimeError("failed to write helper script")

        results = {"tag": tag, "run_label": run_label, "intra_urma": intra_urma, "qp_ports": qp_ports, "commit": commit, "blocked_by_admin": False}
        for mode in ("plain", "d7"):
            rc_r, data_r = ma_exec(
                ma_script, job_file, workers_str,
                f"bash {helper_path} {mode} {base_port}",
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
            if rc_r != 0 or len(reports) != 4:
                _, diag_d = ma_exec(
                    ma_script, job_file, "worker-0",
                    f"d=$(ls -td /mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-{tag}/.build/pooled_combine_profile/node0-* 2>/dev/null | head -n1); "
                    f"echo DIR=$d; tail -n 30 $d/{mode}/*/rank_0.log $d/{mode}/occupancy.json 2>/dev/null | head -c 1400",
                    timeout=60,
                )
                diag_out = diag_d["workers"][0].get("stdout", "")[-1200:] if isinstance(diag_d, dict) and diag_d.get("workers") else str(diag_d)[-600:]
                raise RuntimeError(json.dumps({"failed_mode": mode, "workers": wstat, "diag": diag_out}, ensure_ascii=False))

            reports.sort()
            save_sum = f"/mnt/sfsturbo/tilexr/workspaces/{user}/runs/ep32_{run_label}_{mode}_summary.json"
            sum_cmd = (
                f"cd /mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-{tag} && "
                f"mkdir -p /mnt/sfsturbo/tilexr/workspaces/{user}/runs && "
                f"python3 tests/megamoe_pooled/run_combine_profile.py summary {' '.join(reports)} | tee {save_sum}"
            )
            rc_s, data_s = ma_exec(ma_script, job_file, "worker-0", sum_cmd, timeout=90)
            sw0 = data_s["workers"][0] if isinstance(data_s, dict) and data_s.get("workers") else data_s
            if rc_s != 0 or not (isinstance(sw0, dict) and sw0.get("ok")):
                raise RuntimeError(f"summary {mode} failed: {sw0}")
            summary_obj = json.loads(sw0["stdout"])

            if mode == "d7":
                # Keep full summary on NFS, return compact key intervals over HAPI
                full_intervals = summary_obj.get("intervals_us", {})
                keep_keys = [
                    k for k in full_intervals
                    if not k.startswith("data") or k.startswith(("data0.", "data1.", "data17."))
                ]
                summary_obj["intervals_us"] = {k: full_intervals[k] for k in keep_keys}
                summary_obj["total_interval_keys"] = len(full_intervals)

                node0_dir = posixpath.dirname(reports[0])
                pipe_code = (
                    "import csv, json, statistics, pathlib\n"
                    f"d7_dir = pathlib.Path({node0_dir!r}) / 'd7'\n"
                    "keep = ('task duration(us)','aiv_time(us)','aiv_total_cycles','aiv_vec_time(us)','aiv_vec_ratio',"
                    "'aiv_scalar_time(us)','aiv_scalar_ratio','aiv_mte2_time(us)','aiv_mte2_ratio',"
                    "'aiv_mte3_time(us)','aiv_mte3_ratio','aiv_icache_miss_rate')\n"
                    "def read_rank(p):\n"
                    "  rs = []\n"
                    "  for f in sorted(p.rglob('op_summary*.csv')):\n"
                    "    for raw in csv.DictReader(f.open(encoding='utf-8-sig', newline='')):\n"
                    "      row = {k.strip().lower(): (v or '').strip() for k, v in raw.items() if k}\n"
                    "      if any(row.get(c) == 'pooled_combine_snapshot_d7' for c in ('op name','name','kernel name','op type')):\n"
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
                    "r0 = read_rank(d7_dir / 'prof_0')\n"
                    "all8 = [r for i in range(8) for r in read_rank(d7_dir / f'prof_{i}')]\n"
                    "print(json.dumps({'rank0': agg(r0), 'node0_all8': agg(all8)}))\n"
                )
                pb64 = base64.b64encode(pipe_code.encode("utf-8")).decode("ascii")
                _, pd = ma_exec(ma_script, job_file, "worker-0", f"echo {pb64} | base64 -d | python3 -", timeout=60)
                try:
                    results["pipe_utilization"] = json.loads(pd["workers"][0]["stdout"].strip())
                except Exception as exc:
                    results["pipe_utilization"] = {"parse_error": str(exc), "raw": str(pd)[:400]}

            results[mode] = {"reports": reports, "summary_path": save_sum, "summary": summary_obj}

        if restore_train_flag:
            relaunch_done = restore_train_exact(ma_script, job_file, workers_str, train_dir, train_py)
            results["train_restore"] = relaunch_done

        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        if relaunch_done is None and bool(args.get("restore_on_error", pause_train_flag or restore_train_flag)):
            relaunch_done = restore_train_exact(ma_script, job_file, workers_str, train_dir, train_py)
        sys.stderr.write(json.dumps({"error": str(exc)[:2200], "train_restore": relaunch_done}, ensure_ascii=False)[:2800])
        return 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    ma_script = find_ma_script()
    action = args["action"]
    if action == "build_all":
        return build_all(args, ma_script)
    if action == "run_commit":
        return run_commit(args, ma_script)
    if action == "restore_train":
        res = restore_train_exact(
            ma_script, Path(args["job_file"]), "worker-0,worker-1,worker-2,worker-3",
            args["train_dir"], args["train_py"],
        )
        print(json.dumps({"train_restore": res}, ensure_ascii=False, indent=2))
        return 0
    raise ValueError(f"unknown action: {action}")


if __name__ == "__main__":
    sys.exit(main())
