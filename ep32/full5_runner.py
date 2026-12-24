#!/usr/bin/env python3
"""Build and run MegaMoE v2 FULL 5-POOL (D+W+G+S+C) distributed verification & A/B benchmarks."""
import argparse
import base64
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import warnings


def find_ma_script():
    home = Path.home()
    for base in (
        home / ".codex/plugins/cache/lingqulab/modelarts-worker-ssh",
        home / ".codex/.tmp/marketplaces/lingqulab/plugins/modelarts-worker-ssh",
        home / ".gemini/config/plugins/modelarts-worker-ssh",
        home / ".gemini/config/skills/modelarts-worker-ssh",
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
    sh = (
        f"pkill -TERM -f '{train_dir}/train.py' 2>/dev/null || true\n"
        "pkill -TERM -f 'python.*train\\.py' 2>/dev/null || true\n"
        "for i in $(seq 1 20); do\n"
        f"  pgrep -f 'train\\.py' >/dev/null || break\n"
        "  sleep 1\n"
        "done\n"
        f"pkill -KILL -f '{train_dir}/train.py' 2>/dev/null || true\n"
        "pkill -KILL -f 'python.*train\\.py' 2>/dev/null || true\n"
        "sleep 1\n"
        "python3 - <<'PY'\n"
        "import subprocess\n"
        "ls = [l for l in subprocess.check_output(['ps', '-eo', 'pid,args'], text=True).splitlines() if 'train.py' in l and 'python3 -' not in l]\n"
        "print('REMAINING=' + str(len(ls)))\n"
        "PY\n"
    )
    b64 = base64.b64encode(sh.encode("utf-8")).decode("ascii")
    return ma_exec(ma_script, job_file, workers, f"echo {b64} | base64 -d | bash -s", timeout=60)


def restore_train_exact(ma_script, job_file, workers, train_dir, train_py):
    py_code = (
        "import os, signal, subprocess, time\n"
        f"d = {train_dir!r}\n"
        f"py = {train_py!r}\n"
        "def get():\n"
        "    return [l for l in subprocess.check_output(['ps', '-eo', 'pid,args'], text=True).splitlines() if f'{d}/train.py' in l and 'python3 -' not in l]\n"
        "by_r = {}\n"
        "for l in get():\n"
        "    parts = l.split()\n"
        "    if len(parts) >= 2:\n"
        "        by_r.setdefault(parts[-2], []).append(int(parts[0]))\n"
        "for pids in by_r.values():\n"
        "    for pid in sorted(pids)[1:]:\n"
        "        try:\n"
        "            os.kill(pid, signal.SIGTERM)\n"
        "        except ProcessLookupError:\n"
        "            pass\n"
        "for r in range(8):\n"
        "    if str(r) not in by_r:\n"
        "        subprocess.Popen([py, f'{d}/train.py', str(r), '43200'], cwd=d, stdin=subprocess.DEVNULL, stdout=open(f'{d}/rank{r}.log', 'ab'), stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)\n"
        "time.sleep(2)\n"
        "print('TRAIN_EXACT=' + str(len(get())))\n"
    )
    b64 = base64.b64encode(py_code.encode("utf-8")).decode("ascii")
    rc, data = ma_exec(ma_script, job_file, workers, f"echo {b64} | base64 -d | python3 -", timeout=60)
    if isinstance(data, dict) and data.get("workers"):
        return {w["name"]: (w.get("stdout") or "").strip() for w in data["workers"]}
    return {"rc": rc, "raw": str(data)[:400]}


def probe_nodes(args, ma_script):
    job_file = Path(args["job_file"])
    workers_str = args.get("workers") or ",".join(f"worker-{i}" for i in range(16))
    train_marker = args.get("train_marker") or "synthetic-training-20261221T022447Z/train.py"
    probe_py = (
        "import json, re, subprocess\n"
        f"marker = {train_marker!r}\n"
        "ip = subprocess.check_output(['hostname', '-I'], text=True).split()[0]\n"
        "load1 = open('/proc/loadavg').read().split()[0]\n"
        "ps_lines = subprocess.check_output(['ps', '-eo', 'pid,args'], text=True).splitlines()\n"
        "train_n = sum(1 for l in ps_lines if marker in l and 'python3 -' not in l)\n"
        "other = []\n"
        "for dev in range(8):\n"
        "    out = subprocess.check_output(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)], text=True)\n"
        "    for pid in re.findall('Process id:([0-9]+)', out):\n"
        "        try:\n"
        "            c = open(f'/proc/{pid}/cmdline', 'rb').read().replace(b'\\x00', b' ').decode('utf-8', 'replace').strip()\n"
        "        except Exception:\n"
        "            c = '?'\n"
        "        if marker not in c and 'train.py' not in c:\n"
        "            other.append(f'dev{dev}:{pid}:{c[:70]}')\n"
        "            break\n"
        "    if len(other) >= 3:\n"
        "        break\n"
        "print(json.dumps({'ip': ip, 'load1': load1, 'train_n': train_n, 'other_npu': other}))\n"
    )
    b64 = base64.b64encode(probe_py.encode("utf-8")).decode("ascii")
    rc, data = ma_exec(ma_script, job_file, workers_str, f"echo {b64} | base64 -d | python3 -", timeout=60)
    out = {"rc": rc, "workers": {}}
    if isinstance(data, dict) and data.get("workers"):
        for w in data["workers"]:
            raw = (w.get("stdout") or "").strip()
            try:
                out["workers"][w["name"]] = json.loads(raw)
            except Exception:
                out["workers"][w["name"]] = {"ok": w.get("ok"), "out": raw[:200], "err": (w.get("stderr") or "")[:200]}
    else:
        out["raw"] = str(data)[:800]
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if rc == 0 else 1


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


def build_full5(args, ma_script):
    job_file = Path(args["job_file"])
    user = args["user"]
    green_repo = Path(args["green_repo"])
    sdk_prefix = args["sdk_prefix"]
    commits = args["commits"]
    build_worker = args.get("build_worker") or "worker-8"
    cache_workers = args.get("cache_workers") or "worker-8,worker-9,worker-10,worker-11"
    fetch_refs = args.get("fetch_refs") or ["codex/megamoe-pooled-dev", "combine-merge"]

    r_fetch = run_cmd(["git", "-C", str(green_repo), "fetch", "origin", *fetch_refs], timeout=120)
    if r_fetch.returncode != 0:
        sys.stderr.write("git fetch failed: " + (r_fetch.stdout + r_fetch.stderr)[-1000:])
        return 1

    out = {"build_worker": build_worker, "uploaded": {}, "built": {}}
    for item in commits:
        tag = item["tag"]
        commit = item["commit"]
        k_extra = list(item.get("kernel_extra_flags") or [])
        h_extra = list(item.get("host_extra_flags") or [])
        k_extra_str = " ".join(k_extra)
        h_extra_str = " ".join(h_extra)
        dest = f"/mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-full5-{tag}"
        if item.get("skip_if_built"):
            chk_sh = (
                f'cd "{dest}" && python3 - <<\'PY\'\n'
                "import hashlib, json\nfrom pathlib import Path\n"
                "b = Path('.build/pooled_full5')\ninfo = {}\n"
                "for name in ('full5_distributed.o', 'full5_distributed_profiled.o', 'full5_distributed_host'):\n"
                "    p = b / name\n    data = p.read_bytes()\n"
                "    info[name] = {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}\n"
                "print('FULL5_BUILD_JSON ' + json.dumps(info))\nPY\n"
            )
            cb64 = base64.b64encode(chk_sh.encode("utf-8")).decode("ascii")
            rc_c, data_c = ma_exec(ma_script, job_file, build_worker, f"echo {cb64} | base64 -d | bash -s", timeout=60)
            wc = data_c["workers"][0] if isinstance(data_c, dict) and data_c.get("workers") else data_c
            if rc_c == 0 and isinstance(wc, dict) and wc.get("ok"):
                for line in (wc.get("stdout") or "").splitlines():
                    if line.startswith("FULL5_BUILD_JSON "):
                        out["built"][tag] = json.loads(line.split(" ", 1)[1])
                if tag in out["built"]:
                    out["uploaded"][tag] = {"commit": commit, "dest": dest, "reused": True}
                    continue

        if item.get("copy_from_tag"):
            src_dest = f"/mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-full5-{item['copy_from_tag']}"
            cp_sh = f'rm -rf "{dest}" && cp -a "{src_dest}" "{dest}" && rm -rf "{dest}/.build/pooled_full5"'
            rc_cp, data_cp = ma_exec(ma_script, job_file, build_worker, cp_sh, timeout=90)
            if rc_cp != 0:
                sys.stderr.write(f"copy_from_tag {tag} failed: " + json.dumps(data_cp)[:1000])
                return 1
            out["uploaded"][tag] = {
                "commit": commit,
                "dest": dest,
                "copied_from": item["copy_from_tag"],
                "kernel_extra_flags": k_extra,
                "host_extra_flags": h_extra,
            }
        elif not item.get("skip_upload"):
            tmp_export = Path(tempfile.mkdtemp(prefix=f"full5_export_{tag}_"))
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
                out["uploaded"][tag] = {
                    "commit": commit,
                    "dest": dest,
                    "kernel_extra_flags": k_extra,
                    "host_extra_flags": h_extra,
                    "elapsed_s": up_json.get("elapsed_s") if isinstance(up_json, dict) else None,
                }
            finally:
                shutil.rmtree(tmp_export, ignore_errors=True)
        else:
            out["uploaded"][tag] = {
                "commit": commit, "dest": dest, "skip_upload": True,
                "kernel_extra_flags": k_extra, "host_extra_flags": h_extra,
            }

        common_hdr = (
            "set -euo pipefail\n"
            f'REPO="{dest}"\n'
            'cd "$REPO"\n'
            f'export TILEXR_PREFIX="{sdk_prefix}"\n'
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
            f'export PYTHONPYCACHEPREFIX="/tmp/tilexr/{user}/pycache_full5_{tag}"\n'
            'mkdir -p "$PYTHONPYCACHEPREFIX" .build/pooled_full5\n'
            'sdk="$ASCEND_HOME_PATH"\n'
            'tilexr_include="$TILEXR_PREFIX/include"\n'
            'tilexr_library="$TILEXR_PREFIX/lib64"\n'
            'build_dir="$REPO/.build/pooled_full5"\n'
            f'kernel_flags=(-O2 --npu-arch=dav-3510 --cce-aicore-only -mllvm -enable-hiipu-vf-loop-unroll -mllvm -cce-aicore-dcpreload-args=false -Wno-deprecated-declarations -std=c++20 -Ideep_gemm/include -I"$tilexr_include" -I"$sdk/aarch64-linux/asc/include/adv_api" {k_extra_str})\n'
            f'host_flags=(-std=c++20 -O2 -Wall -Wextra -Werror -Ideep_gemm/include -I"$tilexr_include" -I"$sdk/include" {h_extra_str})\n'
        )
        build_sh1 = (
            common_hdr +
            "python3 - <<'PY'\n"
            "from pathlib import Path\n"
            "for p in Path('.').rglob('*'):\n"
            "    if p.is_file() and p.suffix in {'.sh','.py','.hpp','.cpp','.asc','.h'} and '.build' not in p.parts:\n"
            "        raw = p.read_bytes()\n"
            "        if b'\\r\\n' in raw:\n"
            "            p.write_bytes(raw.replace(b'\\r\\n', b'\\n'))\n"
            "PY\n"
            'rm -f /tmp/f5_b_*.log\n'
            'CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$sdk/bin/bisheng" "${kernel_flags[@]}" -c tests/megamoe_pooled/full5_stage4_npu.asc -o "$build_dir/full5.rel.o" > /tmp/f5_b_stage4.log 2>&1 & p1=$!\n'
            'CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$sdk/bin/bisheng" "${kernel_flags[@]}" -c tests/megamoe_pooled/combine_clock.asc -o "$build_dir/clock.rel.o" > /tmp/f5_b_clock.log 2>&1 & p3=$!\n'
            '"${CXX:-g++}" "${host_flags[@]}" tests/megamoe_pooled/full5_distributed_host.cpp -L"$tilexr_library" -ltile-comm -L"$sdk/lib64" -lascendcl -ldl -Wl,-rpath,"$tilexr_library" -Wl,-rpath,"$sdk/lib64" -o "$build_dir/full5_distributed_host" > /tmp/f5_b_host.log 2>&1 & p4=$!\n'
            'fail=0\n'
            'for p in $p1 $p3 $p4; do wait "$p" || fail=1; done\n'
            'if [ "$fail" -ne 0 ]; then\n'
            '  for lf in /tmp/f5_b_stage4.log /tmp/f5_b_clock.log /tmp/f5_b_host.log; do\n'
            '    echo "=== $lf ===" >&2; tail -n 30 "$lf" >&2\n'
            '  done\n'
            '  exit 1\n'
            'fi\n'
            '"$sdk/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file "$build_dir/full5.rel.o" "$build_dir/clock.rel.o" -o "$build_dir/full5_distributed.o"\n'
            'echo STEP1_OK\n'
        )
        b64_1 = base64.b64encode(build_sh1.encode("utf-8")).decode("ascii")
        rc_b1, data_b1 = ma_exec(ma_script, job_file, build_worker, f"echo {b64_1} | base64 -d | bash -s", timeout=240)
        w1 = data_b1["workers"][0] if isinstance(data_b1, dict) and data_b1.get("workers") else data_b1
        if rc_b1 != 0 or not (isinstance(w1, dict) and w1.get("ok")):
            sys.stderr.write(json.dumps({"build_err_step1": {tag: w1}}, ensure_ascii=False)[-2600:])
            return 1

        build_sh2 = (
            common_hdr +
            'CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$sdk/bin/bisheng" "${kernel_flags[@]}" -c tests/megamoe_pooled/full5_profiled_npu.asc -o "$build_dir/full5_profiled.rel.o" > /tmp/f5_b_prof.log 2>&1 || { tail -n 40 /tmp/f5_b_prof.log >&2; exit 1; }\n'
            '"$sdk/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file "$build_dir/full5_profiled.rel.o" "$build_dir/clock.rel.o" -o "$build_dir/full5_distributed_profiled.o"\n'
            "python3 - <<'PY'\n"
            "import hashlib, json\n"
            "from pathlib import Path\n"
            "b = Path('.build/pooled_full5')\n"
            "info = {}\n"
            "for name in ('full5_distributed.o', 'full5_distributed_profiled.o', 'full5_distributed_host'):\n"
            "    p = b / name\n"
            "    data = p.read_bytes()\n"
            "    info[name] = {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}\n"
            "print('FULL5_BUILD_JSON ' + json.dumps(info))\n"
            "PY\n"
        )
        b64 = base64.b64encode(build_sh2.encode("utf-8")).decode("ascii")
        rc_b, data_b = ma_exec(ma_script, job_file, build_worker, f"echo {b64} | base64 -d | bash -s", timeout=240)
        w0 = data_b["workers"][0] if isinstance(data_b, dict) and data_b.get("workers") else data_b
        if rc_b != 0 or not (isinstance(w0, dict) and w0.get("ok")):
            sys.stderr.write(json.dumps({"build_err_step2": {tag: w0}}, ensure_ascii=False)[-2600:])
            return 1
        for line in (w0.get("stdout") or "").splitlines():
            if line.startswith("FULL5_BUILD_JSON "):
                out["built"][tag] = json.loads(line.split(" ", 1)[1])

    ref_paths = " ".join(
        f"/mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-full5-{item['tag']}/.build/pooled_full5"
        for item in commits
    )
    rc_ref, _ = ma_exec(ma_script, job_file, cache_workers, f"ls {ref_paths} >/dev/null && echo CACHE_OK", timeout=60)
    out["cache_refresh_rc"] = rc_ref
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def check_other_npu_procs(ma_script, job_file, workers_str, train_marker):
    check_py = (
        "import re, subprocess\n"
        f"marker = {train_marker!r}\n"
        "other = []\n"
        "for dev in range(8):\n"
        "    out = subprocess.check_output(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)], text=True)\n"
        "    for pid in re.findall('Process id:([0-9]+)', out):\n"
        "        try:\n"
        "            c = open(f'/proc/{pid}/cmdline', 'rb').read().replace(b'\\x00', b' ').decode('utf-8', 'replace').strip()\n"
        "        except Exception:\n"
        "            c = '?'\n"
        "        if marker not in c and 'train.py' not in c:\n"
        "            other.append(f'dev{dev}:{pid}:{c[:80]}')\n"
        "            break\n"
        "    if other:\n"
        "        break\n"
        "if other:\n"
        "    print(' | '.join(other))\n"
    )
    cb64 = base64.b64encode(check_py.encode("utf-8")).decode("ascii")
    _, data_c = ma_exec(ma_script, job_file, workers_str, f"echo {cb64} | base64 -d | python3 -", timeout=45)
    return [
        {"name": w.get("name"), "procs": (w.get("stdout") or "").strip()[:300]}
        for w in (data_c.get("workers") or [])
        if isinstance(data_c, dict) and (w.get("stdout") or "").strip()
    ]


def run_full5(args, ma_script):
    job_file = Path(args["job_file"])
    user = args["user"]
    sdk_prefix = args["sdk_prefix"]
    workers_str = args["workers"]
    worker_list = workers_str.split(",")
    lead_worker = worker_list[0]
    worker_ips = args["worker_ips"]
    master_ip = args["master_ip"]
    base_port = int(args.get("base_port", 29750))
    pause_train_flag = bool(args.get("pause_train", True))
    restore_train_flag = bool(args.get("restore_train", True))
    restore_on_error = bool(args.get("restore_on_error", True))
    train_dir = args.get("train_dir", "/unused")
    train_py = args.get("train_py", "/unused")
    train_marker = f"{train_dir}/train.py"
    runs = args["runs"]

    active_other = check_other_npu_procs(ma_script, job_file, workers_str, train_marker)
    if active_other:
        print(json.dumps({"blocked_by_other": True, "active_other": active_other}, ensure_ascii=False, indent=2))
        return 0

    relaunch_done = None
    try:
        if pause_train_flag:
            stop_train(ma_script, job_file, workers_str, train_dir)

        cases = "\n".join(f"  {ip}) NODE_RANK={idx} ;;" for idx, ip in enumerate(worker_ips))
        nnodes = len(worker_ips)
        fast_b2b = bool(args.get("fast_back_to_back", False))
        out = {"workers": workers_str, "blocked_by_other": False, "runs": []}

        # Prepare all helper scripts upfront (single SSH call in fast_b2b mode to cut inter-run gap)
        prepared = []
        for run_idx, rspec in enumerate(runs):
            tag = rspec["tag"]
            run_label = rspec.get("run_label") or f"{tag}_r{run_idx}"
            domain = int(rspec.get("domain", run_idx))
            tokens = int(rspec.get("tokens", 1024))
            local_experts = int(rspec.get("local_experts", 6))
            topk = int(rspec.get("topk", 6))
            shared = int(rspec.get("shared", 0))
            hidden = int(rspec.get("hidden", 5120))
            verify = int(rspec.get("verify", 1))
            warmup = int(rspec.get("warmup", 5))
            iterations = int(rspec.get("iterations", 25))
            cold_l2 = int(rspec.get("cold_l2", 0))
            profile = int(rspec.get("profile", 0))
            split32 = int(rspec.get("split32", 0))
            gmm_opt = rspec.get("gmm_opt")
            ng = int(rspec.get("ng", 32))
            nw = int(rspec.get("nw", 16))
            nd = int(rspec.get("nd", 32 if split32 else 16))
            ns = int(rspec.get("ns", 16))
            nc = int(rspec.get("nc", 0 if split32 else 16))
            port = int(rspec.get("port", base_port))
            intra_node = rspec.get("intra_node", "auto")
            qp_ports = rspec.get("qp_ports", "auto")
            clock_align = int(rspec.get("clock_align", 1))
            clock_align_mode = rspec.get("clock_align_mode", "each")
            timeout_s = int(rspec.get("timeout", 300))

            repo_dir = f"/mnt/sfsturbo/tilexr/workspaces/{user}/repos/DeepGEMM-Ascend-full5-{tag}"
            log_parent = f"/mnt/sfsturbo/tilexr/workspaces/{user}/runs/full5_{run_label}"
            helper_path = f"/mnt/sfsturbo/tilexr/workspaces/{user}/scripts/run_full5_{run_label}.sh"
            extra_cli = f" --split32 {split32}"
            if gmm_opt is not None:
                extra_cli += f" --gmm-opt {int(gmm_opt)}"

            helper_sh = (
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                f'REPO="{repo_dir}"\n'
                'cd "$REPO"\n'
                'ls "$REPO/.build/pooled_full5/full5_distributed_host" >/dev/null\n'
                'IP="$(hostname -I | awk \'{print $1}\')"\n'
                'case "$IP" in\n'
                f"{cases}\n"
                '  *) echo "Unknown IP: $IP" >&2; exit 2 ;;\n'
                "esac\n"
                f'export TILEXR_PREFIX="{sdk_prefix}"\n'
                "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
                f'export PYTHONPYCACHEPREFIX="/tmp/tilexr/{user}/pycache_full5_{run_label}"\n'
                f'export ASCEND_PROCESS_LOG_PATH="/tmp/tilexr/{user}/plog_full5_{run_label}_n${{NODE_RANK}}"\n'
                "export ASCEND_SLOG_PRINT_TO_STDOUT=0\n"
                f'mkdir -p "$PYTHONPYCACHEPREFIX" "$ASCEND_PROCESS_LOG_PATH" "{log_parent}"\n'
                "python3 tests/megamoe_pooled/run_full5_distributed.py \\\n"
                f"  --nnodes {nnodes} --node-rank \"$NODE_RANK\" --local-ranks 8 \\\n"
                f"  --master-addr {master_ip} --master-port {port} --domain {domain} \\\n"
                f'  --log-dir "{log_parent}" \\\n'
                f"  --tokens {tokens} --local-experts {local_experts} --topk {topk} --shared {shared} --hidden {hidden} \\\n"
                f"  --ng {ng} --nw {nw} --nd {nd} --ns {ns} --nc {nc} \\\n"
                f"  --intra-node {intra_node} --qp-ports {qp_ports} \\\n"
                f"  --verify {verify} --warmup {warmup} --iterations {iterations} \\\n"
                f"  --clock-align {clock_align} --clock-align-mode {clock_align_mode} \\\n"
                f"  --cold-l2 {cold_l2} --profile {profile} --timeout {timeout_s}{extra_cli}\n"
            )
            prepared.append({
                "rspec": rspec, "tag": tag, "run_label": run_label, "log_parent": log_parent,
                "helper_path": helper_path, "helper_sh": helper_sh, "timeout_s": timeout_s,
                "params": {
                    "tokens": tokens, "local_experts": local_experts, "topk": topk,
                    "shared": shared, "hidden": hidden, "split32": split32, "gmm_opt": gmm_opt,
                    "cores": f"{ng}G+{nw}W+{nd}D+{ns}S+{nc}C", "intra_node": intra_node,
                    "qp_ports": qp_ports, "cold_l2": cold_l2, "profile": profile,
                    "verify": verify, "warmup": warmup, "iterations": iterations,
                },
            })

        if fast_b2b and prepared:
            bundle = f"mkdir -p /mnt/sfsturbo/tilexr/workspaces/{user}/scripts\n"
            for pr in prepared:
                hb64 = base64.b64encode(pr["helper_sh"].encode("utf-8")).decode("ascii")
                bundle += f"echo {hb64} | base64 -d > {pr['helper_path']} && chmod +x {pr['helper_path']}\n"
            bb64 = base64.b64encode(bundle.encode("utf-8")).decode("ascii")
            rc_w, _ = ma_exec(ma_script, job_file, lead_worker, f"echo {bb64} | base64 -d | bash -s", timeout=45)
            if rc_w != 0:
                raise RuntimeError("failed to pre-write helper scripts")

        deferred_parses = []
        for pr in prepared:
            rspec = pr["rspec"]
            tag = pr["tag"]
            run_label = pr["run_label"]
            log_parent = pr["log_parent"]
            helper_path = pr["helper_path"]
            timeout_s = pr["timeout_s"]
            if not fast_b2b:
                hb64 = base64.b64encode(pr["helper_sh"].encode("utf-8")).decode("ascii")
                rc_w, _ = ma_exec(
                    ma_script, job_file, lead_worker,
                    f"mkdir -p /mnt/sfsturbo/tilexr/workspaces/{user}/scripts && echo {hb64} | base64 -d > {helper_path} && chmod +x {helper_path}",
                    timeout=45,
                )
                if rc_w != 0:
                    raise RuntimeError(f"failed to write helper script for {run_label}")

            rc_r, data_r = ma_exec(ma_script, job_file, workers_str, f"bash {helper_path}", timeout=timeout_s + 90)
            node_results = []
            node0_log_dir = None
            all_pass = (rc_r == 0)
            for w in (data_r.get("workers") or []) if isinstance(data_r, dict) else []:
                wout = (w.get("stdout") or "").strip()
                werr = (w.get("stderr") or "").strip()
                parsed = None
                try:
                    jstart = wout.find("{")
                    if jstart >= 0:
                        parsed = json.loads(wout[jstart:])
                except Exception:
                    parsed = None
                status = parsed.get("status") if isinstance(parsed, dict) else None
                if status != "PASS" or not w.get("ok"):
                    all_pass = False
                if isinstance(parsed, dict) and parsed.get("node_rank") == 0:
                    node0_log_dir = parsed.get("log_dir")
                node_results.append({
                    "worker": w.get("name"),
                    "ok": w.get("ok"),
                    "rc": w.get("exit_code"),
                    "status": status,
                    "log_dir": parsed.get("log_dir") if isinstance(parsed, dict) else None,
                    "error": parsed.get("error") if isinstance(parsed, dict) else (werr[-400:] if werr else None),
                })

            run_entry = {
                "tag": tag,
                "run_label": run_label,
                "commit": rspec.get("commit"),
                "params": pr["params"],
                "all_pass": all_pass,
                "nodes": node_results,
            }
            out["runs"].append(run_entry)
            if node0_log_dir:
                deferred_parses.append((run_entry, node0_log_dir))
            elif not all_pass:
                diag_sh = (
                    f'd=$(ls -td "{log_parent}"/full5-node* 2>/dev/null | head -n1); '
                    'echo "DIR=$d"; '
                    'for f in "$d"/rank_*.log; do [ -f "$f" ] && echo "--- $f ---" && tail -n 15 "$f"; done | head -c 1600'
                )
                db64 = base64.b64encode(diag_sh.encode("utf-8")).decode("ascii")
                _, dd = ma_exec(ma_script, job_file, lead_worker, f"echo {db64} | base64 -d | bash -s", timeout=45)
                run_entry["diag"] = dd["workers"][0].get("stdout", "")[-1400:] if isinstance(dd, dict) and dd.get("workers") else str(dd)[:600]

            if not fast_b2b:
                post_other = check_other_npu_procs(ma_script, job_file, workers_str, train_marker)
                if post_other:
                    run_entry["contaminated"] = True
                    run_entry["post_other_npu"] = post_other
                    out["contaminated"] = True
                    break
            if not all_pass and bool(rspec.get("stop_on_fail", False)):
                break

        if fast_b2b:
            post_other = check_other_npu_procs(ma_script, job_file, workers_str, train_marker)
            if post_other:
                out["contaminated"] = True
                out["post_other_npu"] = post_other

        for run_entry, node0_log_dir in deferred_parses:
            parse_py = (
                "import json, re, statistics\n"
                "from pathlib import Path\n"
                f"ld = Path({node0_log_dir!r})\n"
                "txt = (ld / 'rank_0.log').read_text(errors='replace')\n"
                "lines = txt.splitlines()\n"
                "res = {'tilexr_ports': [], 'config': [], 'verify': [], 'bench_summary': [], 'iters_max_us': [], 'profile_lines': [], 'fail_lines': []}\n"
                "in_prof = False\n"
                "for line in lines:\n"
                "    if line.startswith('[TILEXR-PORTS]'): res['tilexr_ports'].append(line)\n"
                "    elif line.startswith('FULL5_CONFIG '): res['config'].append(line)\n"
                "    elif line.startswith('FULL5_VERIFY '): res['verify'].append(line)\n"
                "    elif line.startswith('FULL5_BENCH_SUMMARY '): res['bench_summary'].append(line)\n"
                "    elif line.startswith('FULL5_ITER '):\n"
                "        m = re.search(r'max_us=([0-9.]+)', line)\n"
                "        if m: res['iters_max_us'].append(float(m.group(1)))\n"
                "    elif 'FAIL' in line or 'ERROR' in line or 'Exception' in line:\n"
                "        if len(res['fail_lines']) < 10: res['fail_lines'].append(line[:240])\n"
                "    if 'FULL5 CLUSTER PROFILE' in line:\n"
                "        in_prof = True\n"
                "    if in_prof:\n"
                "        if len(res['profile_lines']) < 80:\n"
                "            res['profile_lines'].append(line)\n"
                "        if line.startswith('====') and 'FULL5 CLUSTER PROFILE' not in line:\n"
                "            in_prof = False\n"
                "vals = sorted(res['iters_max_us'])\n"
                "if vals:\n"
                "    res['iters_stats'] = {'n': len(vals), 'min': vals[0], 'p50': round(statistics.median(vals), 2), 'p95': vals[min(len(vals)-1, (len(vals)*95)//100)], 'max': vals[-1], 'mean': round(statistics.mean(vals), 2)}\n"
                "del res['iters_max_us']\n"
                "pjson = ld / 'profile' / 'profile_cluster_summary.json'\n"
                "if pjson.is_file(): res['profile_cluster_summary_path'] = str(pjson)\n"
                "print(json.dumps(res, ensure_ascii=False))\n"
            )
            pb64 = base64.b64encode(parse_py.encode("utf-8")).decode("ascii")
            _, pd = ma_exec(ma_script, job_file, lead_worker, f"echo {pb64} | base64 -d | python3 -", timeout=60)
            try:
                run_entry["rank0"] = json.loads(pd["workers"][0]["stdout"].strip())
            except Exception as exc:
                run_entry["rank0_parse_error"] = str(exc)

        if restore_train_flag and not out.get("contaminated"):
            relaunch_done = restore_train_exact(ma_script, job_file, workers_str, train_dir, train_py)
            out["train_restore"] = relaunch_done

        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        if relaunch_done is None and (restore_on_error or pause_train_flag or restore_train_flag):
            relaunch_done = restore_train_exact(ma_script, job_file, workers_str, train_dir, train_py)
        sys.stderr.write(json.dumps({"error": str(exc)[:2200], "train_restore": relaunch_done}, ensure_ascii=False)[:2800])
        return 1


def cleanup_own_full5(args, ma_script):
    job_file = Path(args["job_file"])
    user = args["user"]
    workers_str = args["workers"]
    sh = (
        f"pkill -TERM -f '/workspaces/{user}/repos/DeepGEMM-Ascend-full5-' 2>/dev/null || true\n"
        f"pkill -TERM -f '/workspaces/{user}/scripts/run_full5_' 2>/dev/null || true\n"
        "sleep 2\n"
        f"pkill -KILL -f '/workspaces/{user}/repos/DeepGEMM-Ascend-full5-' 2>/dev/null || true\n"
        f"pkill -KILL -f '/workspaces/{user}/scripts/run_full5_' 2>/dev/null || true\n"
        "python3 - <<'PY'\n"
        "import subprocess\n"
        f"needle = '/workspaces/{user}/repos/DeepGEMM-Ascend-full5-'\n"
        "ls = [l for l in subprocess.check_output(['ps', '-eo', 'pid,args'], text=True).splitlines() if needle in l and 'python3 -' not in l]\n"
        "print('OWN_FULL5_REMAINING=' + str(len(ls)))\n"
        "PY\n"
    )
    b64 = base64.b64encode(sh.encode("utf-8")).decode("ascii")
    rc, data = ma_exec(ma_script, job_file, workers_str, f"echo {b64} | base64 -d | bash -s", timeout=60)
    res = {}
    if isinstance(data, dict) and data.get("workers"):
        res = {w["name"]: (w.get("stdout") or "").strip() for w in data["workers"]}
    else:
        res = {"rc": rc, "raw": str(data)[:400]}
    print(json.dumps({"cleanup_own_full5": res}, ensure_ascii=False, indent=2))
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    ma_script = find_ma_script()
    action = args["action"]
    if action == "probe_nodes":
        return probe_nodes(args, ma_script)
    if action == "build_full5":
        return build_full5(args, ma_script)
    if action == "run_full5":
        return run_full5(args, ma_script)
    if action == "cleanup_own_full5":
        return cleanup_own_full5(args, ma_script)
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
