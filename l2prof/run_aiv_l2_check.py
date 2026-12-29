import base64
import json
import os
import subprocess
import sys

TAR_B64 = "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"

REMOTE_SCRIPT = r"""set -euo pipefail
source /usr/local/Ascend/cann-9.2.2/set_env.sh
sdk="${ASCEND_HOME_PATH:-/usr/local/Ascend/cann-9.2.2}"
WORK="__WORK__"
REPO_INC="__REPO_INC__"
cd "$WORK"

CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$sdk/bin/bisheng" \
  -O2 --npu-arch=dav-3510 --cce-aicore-only \
  -mllvm -enable-hiipu-vf-loop-unroll \
  -mllvm -cce-aicore-dcpreload-args=false \
  -Wno-deprecated-declarations -std=c++20 \
  -I"$REPO_INC" \
  -I"$sdk/aarch64-linux/asc/include/adv_api" \
  -c gmm_l2_aiv_interfere.asc -o aiv_kern.rel.o

"$sdk/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file \
  aiv_kern.rel.o -o aiv_kern.o

g++ -O2 -std=c++20 \
  -I"$REPO_INC" -I"$sdk/include" \
  gmm_l2_aiv_l2prof_host.cpp \
  -L"$sdk/lib64" -lascendcl -Wl,-rpath,"$sdk/lib64" \
  -o aiv_host

python3 - "$WORK" <<'PYEOF'
import csv, glob, json, os, shutil, subprocess, sys

work = sys.argv[1]
info = subprocess.check_output(["npu-smi", "info"], text=True, errors="replace")
dev = next((str(d) for d in range(8) if f"No running processes found in NPU {d}" in info), "")
assert dev != "", "ERR_NO_IDLE_NPU"

def agg_group(rows, prefix):
    keys = [
        f"{prefix}_read_close_hit", f"{prefix}_read_close_miss", f"{prefix}_read_close_victim",
        f"{prefix}_read_far_hit", f"{prefix}_read_far_miss", f"{prefix}_read_far_victim",
        f"{prefix}_write_close_hit", f"{prefix}_write_close_miss", f"{prefix}_write_close_victim",
        f"{prefix}_write_far_hit", f"{prefix}_write_far_miss", f"{prefix}_write_far_victim",
    ]
    tot = {k: 0 for k in keys}
    times = []
    for rw in rows:
        times.append(float(rw[f"{prefix}_time(us)"]))
        for k in keys:
            tot[k] += int(float(rw[k]))
    rh = tot[f"{prefix}_read_close_hit"] + tot[f"{prefix}_read_far_hit"]
    rm = tot[f"{prefix}_read_close_miss"] + tot[f"{prefix}_read_far_miss"]
    rv = tot[f"{prefix}_read_close_victim"] + tot[f"{prefix}_read_far_victim"]
    rt = rh + rm + rv
    wh = tot[f"{prefix}_write_close_hit"] + tot[f"{prefix}_write_far_hit"]
    wm = tot[f"{prefix}_write_close_miss"] + tot[f"{prefix}_write_far_miss"]
    wv = tot[f"{prefix}_write_close_victim"] + tot[f"{prefix}_write_far_victim"]
    wt = wh + wm + wv
    return {
        "cnt": len(times),
        "time_mean_us": round(sum(times) / len(times), 2) if times else 0.0,
        "time_min_max_us": [round(min(times), 2), round(max(times), 2)] if times else [0.0, 0.0],
        "r_hit_pct": round(100.0 * rh / rt, 2) if rt else 0.0,
        "r_miss_pct": round(100.0 * rm / rt, 2) if rt else 0.0,
        "r_victim_pct": round(100.0 * rv / rt, 2) if rt else 0.0,
        "r_total_reqs": rt,
        "w_hit_pct": round(100.0 * wh / wt, 2) if wt else 0.0,
        "w_miss_pct": round(100.0 * wm / wt, 2) if wt else 0.0,
        "w_victim_pct": round(100.0 * wv / wt, 2) if wt else 0.0,
        "w_total_reqs": wt,
    }

out = {"device": int(dev), "runs": []}
for num_exp in (2, 1):
    for mode in (0, 1, 2, 3):
        odir = os.path.join(work, f"opprof_e{num_exp}_m{mode}")
        if os.path.exists(odir):
            shutil.rmtree(odir)
        os.makedirs(odir, exist_ok=True)
        cmd = [
            "msprof", "op",
            "--aic-metrics=L2Cache",
            "--replay-mode=application",
            "--launch-skip-before-match", "5",
            "--launch-count", "1",
            f"--output={odir}",
            os.path.join(work, "aiv_host"),
            os.path.join(work, "aiv_kern.o"),
            dev,
            str(mode),
            str(num_exp),
            "5",
            "1",
        ]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        done_line = next((ln for ln in p.stdout.splitlines() if ln.startswith("DONE ")), "")
        l2_csvs = sorted(glob.glob(os.path.join(odir, "**", "L2Cache.csv"), recursive=True))
        bi_csvs = sorted(glob.glob(os.path.join(odir, "**", "OpBasicInfo.csv"), recursive=True))
        task_dur = None
        if bi_csvs:
            with open(bi_csvs[0], newline="") as f:
                for row in csv.DictReader(f):
                    if row.get("Task Duration(us)"):
                        task_dur = float(row["Task Duration(us)"])
        rec = {"num_exp": num_exp, "mode": mode, "rc": p.returncode, "done": done_line, "task_dur_us": task_dur}
        if l2_csvs:
            aic_all, aic_paired, aic_clean, aiv_active = [], [], [], []
            with open(l2_csvs[0], newline="") as f:
                for row in csv.DictReader(f):
                    bid = int(row["block_id"])
                    sub = row.get("sub_block_id", "")
                    is_paired = (bid < 8) or (16 <= bid < 24)
                    if sub == "cube0":
                        aic_all.append(row)
                        (aic_paired if is_paired else aic_clean).append(row)
                    elif sub == "vector0" and is_paired:
                        aiv_active.append(row)
            rec["aic_all"] = agg_group(aic_all, "aic")
            rec["aic_paired_16"] = agg_group(aic_paired, "aic")
            rec["aic_clean_16"] = agg_group(aic_clean, "aic")
            rec["aiv_active_16"] = agg_group(aiv_active, "aiv")
        out["runs"].append(rec)

print("===JSON_BEGIN===")
print(json.dumps(out, ensure_ascii=False))
print("===JSON_END===")
PYEOF
"""


def main() -> None:
    key = os.path.expanduser(r"~/.ssh/public_huabei3_fp8.pem")
    assert os.path.isfile(key), f"missing key {key}"
    ssh_base = [
        "ssh",
        "-i", key,
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=12",
        "-o", "LogLevel=ERROR",
        "-p", "31634",
        "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com",
    ]
    work_dir = "/tmp/tilexr/c00987234/ma-job-a9d147ce-9c23-4b7c-b9de-6c8f9058cc22/l2prof_aiv"
    repo_inc = "/mnt/sfsturbo/tilexr/workspaces/c00987234/repos/DeepGEMM-Ascend-09773d1/deep_gemm/include"

    tar_bytes = base64.b64decode(TAR_B64)
    p_up = subprocess.run(
        ssh_base + [f"mkdir -p {work_dir} && tar -xzf - -C {work_dir}"],
        input=tar_bytes,
        capture_output=True,
        timeout=60,
    )
    assert p_up.returncode == 0, f"upload failed: {p_up.stderr.decode('utf-8', 'replace')}"

    remote = REMOTE_SCRIPT.replace("__WORK__", work_dir).replace("__REPO_INC__", repo_inc)
    p_run = subprocess.run(
        ssh_base + ["bash -s"],
        input=remote.replace("\r\n", "\n").encode("utf-8"),
        capture_output=True,
        timeout=420,
    )
    out = p_run.stdout.decode("utf-8", "replace")
    err = p_run.stderr.decode("utf-8", "replace")
    if p_run.returncode != 0:
        sys.stderr.write(f"remote rc={p_run.returncode}\nstdout_tail:\n{out[-1500:]}\nstderr_tail:\n{err[-1000:]}\n")
        sys.exit(1)

    m0 = out.find("===JSON_BEGIN===")
    m1 = out.find("===JSON_END===")
    assert m0 >= 0 and m1 > m0, f"missing JSON markers, stdout_tail={out[-1500:]}"
    print(out[m0 + len("===JSON_BEGIN==="):m1].strip())


if __name__ == "__main__":
    main()
