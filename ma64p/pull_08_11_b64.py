import base64
import json
import os
import subprocess
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")
DST_ROOT = r"D:\project\moegaMoePod\测试结果\优化记录"

CASES = [
    ("08_ep64_bs1024_L6_F1_16W16D16S16C_opt23", "08_20261222_full5-opt23-swiglu_ep64_bs1024_L6_F1_32G16W16D16S16C"),
    ("09_ep64_bs1024_L6_F1_12W16D8S28C_opt23",  "09_20261222_full5-opt23-tradeoff_ep64_bs1024_L6_F1_32G12W16D8S28C"),
    ("10_ep64_bs1024_L6_F0_16W16D16S16C_opt23", "10_20261222_full5-opt23-swiglu_ep64_bs1024_L6_F0_32G16W16D16S16C"),
    ("11_ep64_bs1024_L6_F0_12W16D8S28C_opt23",  "11_20261222_full5-opt23-tradeoff_ep64_bs1024_L6_F0_32G12W16D8S28C"),
]

p = subprocess.run(
    [sys.executable, MA, "exec", "--input", JOB, "--workers", "worker-0", "--timeout", "90", "--json",
     "--cmd", "base64 -w 0 /tmp/ep64_08_11_traces.tar.xz"],
    capture_output=True, text=True, timeout=120
)
j = json.loads(p.stdout)
b64 = j["workers"][0]["stdout"].strip()
raw = base64.b64decode(b64)

os.makedirs(DST_ROOT, exist_ok=True)
local_tar = os.path.join(DST_ROOT, "_ep64_08_11_traces.tar.xz")
with open(local_tar, "wb") as f:
    f.write(raw)

delivered = []
with tarfile.open(local_tar, "r:xz") as tf:
    for src_name, dst_dir in CASES:
        full_dst = os.path.join(DST_ROOT, dst_dir)
        os.makedirs(full_dst, exist_ok=True)
        for m in tf.getmembers():
            if not m.isfile():
                continue
            if m.name.startswith(src_name + "/"):
                base = os.path.basename(m.name)
                if base.startswith("chrome_trace_") and base.endswith(".json"):
                    tag = src_name.split("_", 1)[1]
                    out_name = base[:-5] + f"_{tag}.json"
                else:
                    out_name = base
                out_path = os.path.join(full_dst, out_name)
                with tf.extractfile(m) as rf, open(out_path, "wb") as wf:
                    wf.write(rf.read())
                delivered.append((dst_dir + "/" + out_name, os.path.getsize(out_path)))
os.remove(local_tar)

dirs = sorted(d for d in os.listdir(DST_ROOT) if os.path.isdir(os.path.join(DST_ROOT, d)))
print(json.dumps({
    "status": "DELIVERED",
    "tar_bytes": len(raw),
    "files_verified": len(delivered),
    "total_bytes": sum(sz for _, sz in delivered),
    "dirs": dirs,
}, ensure_ascii=False))
