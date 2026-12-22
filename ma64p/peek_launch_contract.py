import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")

cmd = (
    "set +e; "
    "D=/mnt/sfsturbo/tilexr/workspaces/hapi-hzy/runs/20261222_091748_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923/nodes/worker-0/logs/full5-node0-20261222T023943Z-2wrr_r1m; "
    "echo '===LOG_FILES==='; ls -la $D 2>/dev/null; "
    "echo '===RESULT_JSON==='; head -n 60 $D/result.json 2>/dev/null; "
    "echo '===RANK0_HEAD==='; head -n 35 $D/rank_0.log 2>/dev/null; "
    "echo '===HZY_SUMMARY==='; head -n 40 /mnt/sfsturbo/tilexr/workspaces/hapi-hzy/runs/20261222_091748_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923/summary/profile_ep64_bs1024_coldl2/profile_cluster_summary.json 2>/dev/null; "
    "echo '===TRAIN_DIR==='; ls -la /home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z 2>/dev/null; "
    "echo '===ROOTINFO_FILES==='; find /mnt/sfsturbo/tilexr /tmp /user/config -maxdepth 4 -name '*rootinfo*' -o -name '*udma*' 2>/dev/null | head -n 15"
)
p = subprocess.run([sys.executable, MA, "exec", "--input", JOB, "--workers", "worker-0", "--timeout", "45", "--json", "--cmd", cmd],
                   capture_output=True, text=True, timeout=60)
res = {}
try:
    j = json.loads(p.stdout)
    res["out"] = j["workers"][0]["stdout"][-5500:]
except Exception:
    res["raw"] = p.stdout[-3000:]
print(json.dumps(res, ensure_ascii=False))
