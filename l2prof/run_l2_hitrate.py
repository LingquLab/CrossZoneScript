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

CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$sdk/bin/bisheng"   -O2 --npu-arch=dav-3510 --cce-aicore-only   -mllvm -enable-hiipu-vf-loop-unroll   -mllvm -cce-aicore-dcpreload-args=false   -Wno-deprecated-declarations -std=c++20   -I"$REPO_INC"   -I"$sdk/aarch64-linux/asc/include/adv_api"   -c gmm_l2_roofline.asc -o kern.rel.o

"$sdk/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file   kern.rel.o -o kern.o

g++ -O2 -std=c++20   -I"$REPO_INC" -I"$sdk/include"   gmm_l2_roofline_l2prof_host.cpp   -L"$sdk/lib64" -lascendcl -Wl,-rpath,"$sdk/lib64"   -o host

IDLE_DEV=""
for d in 0 1 2 3 4 5 6 7; do
  if npu-smi info -t proc-mem -i "$d" 2>&1 | grep -q "No running processes found"; then
    IDLE_DEV="$d"
    break
  fi
done
if [ -z "$IDLE_DEV" ]; then
  echo "ERR_NO_IDLE_NPU"
  exit 1
fi

python3 - "$WORK" "$IDLE_DEV" <<'PYEOF'
import csv, glob, json, os, shutil, subprocess, sys

work, dev = sys.argv[1], sys.argv[2]
results = {"device": int(dev), "msprof_l2cache": [], "msprof_op_check": []}

def parse_op_summary(prof_dir):
    csvs = sorted(glob.glob(os.path.join(prof_dir, "**", "op_summary_*.csv"), recursive=True))
    if not csvs:
        return {"csv_files": sorted(glob.glob(os.path.join(prof_dir, "**", "*.csv"), recursive=True))[:10], "rows": []}
    rows_out = []
    cols = []
    with open(csvs[0], newline="", encoding="utf-8", errors="replace") as f:
        r = csv.DictReader(f)
        cols = r.fieldnames or []
        for row in r:
            op = (row.get("Op Name") or row.get("OP Name") or "")
            tt = (row.get("Task Type") or "")
            if "megamoe_gmm_l2_roofline" in op or "AI_CORE" in tt or "MIX" in tt:
                kept = {}
                for k, v in row.items():
                    kl = (k or "").lower()
                    if any(w in kl for w in ("op name", "task type", "duration", "wait", "l2", "hit", "miss", "victim", "cache", "aic_", "r0_", "r1_", "w_")):
                        kept[k] = v
                rows_out.append(kept)
    return {"csv": os.path.basename(csvs[0]), "all_cols": cols, "num_rows": len(rows_out), "rows": rows_out}

for c in range(7):
    pdir = os.path.join(work, f"prof_l2_c{c}")
    if os.path.exists(pdir):
        shutil.rmtree(pdir)
    os.makedirs(pdir, exist_ok=True)
    cmd = [
        "msprof",
        f"--output={pdir}",
        "--aic-metrics=L2Cache",
        "--task-time=on",
        "--ai-core=on",
        "--aic-mode=task-based",
        "--",
        os.path.join(work, "host"),
        os.path.join(work, "kern.o"),
        dev,
        str(c),
        "5",
        "5",
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    case_line = ""
    for ln in p.stdout.splitlines():
        if ln.startswith("CASE "):
            case_line = ln
    parsed = parse_op_summary(pdir)
    rows = parsed.get("rows", [])
    compact_rows = []
    for idx, rw in enumerate(rows):
        if idx in (0, 1, 4, 5, 6, 7, 8, 9) or len(rows) <= 10:
            compact_rows.append({"launch": idx, **rw})
    results["msprof_l2cache"].append({
        "case": c,
        "rc": p.returncode,
        "case_line": case_line,
        "num_rows": parsed.get("num_rows", 0),
        "all_cols": parsed.get("all_cols", []) if c == 0 else [],
        "rows": compact_rows,
        "err_tail": p.stderr[-300:] if p.returncode != 0 else "",
    })

for c in (0, 5):
    odir = os.path.join(work, f"opprof_l2_c{c}")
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
        os.path.join(work, "host"),
        os.path.join(work, "kern.o"),
        dev,
        str(c),
        "5",
        "1",
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    csvs = sorted(glob.glob(os.path.join(odir, "**", "*.csv"), recursive=True))
    snippets = {}
    for cf in csvs:
        bn = os.path.basename(cf)
        if any(w in bn.lower() for w in ("l2", "cache", "basic", "summary")):
            with open(cf, encoding="utf-8", errors="replace") as f:
                snippets[bn] = f.read()[:2500]
    results["msprof_op_check"].append({
        "case": c,
        "rc": p.returncode,
        "csv_names": [os.path.basename(x) for x in csvs],
        "snippets": snippets,
    })

print("===JSON_BEGIN===")
print(json.dumps(results, ensure_ascii=False))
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
    work_dir = "/tmp/tilexr/c00987234/ma-job-a9d147ce-9c23-4b7c-b9de-6c8f9058cc22/l2prof"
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
    payload = out[m0 + len("===JSON_BEGIN==="):m1].strip()
    if len(payload.encode("utf-8")) > 58000:
        data = json.loads(payload)
        for item in data.get("msprof_l2cache", []):
            item["rows"] = item["rows"][:2] + item["rows"][-3:]
        payload = json.dumps(data, ensure_ascii=False)
    print(payload)


if __name__ == "__main__":
    main()
