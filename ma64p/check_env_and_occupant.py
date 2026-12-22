import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")

def run_py(args, timeout=90):
    p = subprocess.run([sys.executable, MA] + args, capture_output=True, text=True, timeout=timeout)
    return {"rc": p.returncode, "out": p.stdout, "err": p.stderr}

cmd = (
    "set +e; "
    "echo '===NPU_PROCS==='; "
    "pids=$(npu-smi info 2>/dev/null | awk '/Process id/{flag=1;next} flag && /^\\|[[:space:]]*[0-9]/{print $4}' | sort -u | tr '\\n' ','); "
    "echo \"PIDS=$pids\"; "
    "if [ -n \"$pids\" ]; then ps -fp \"${pids%,}\" -o pid,ppid,user,etime,args 2>/dev/null | head -n 12; else echo 'NO_NPU_PROCS_IDLE'; fi; "
    "echo '===HZY_LAUNCH==='; "
    "RDIR=/mnt/sfsturbo/tilexr/workspaces/hapi-hzy/runs/20261222_091748_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923; "
    "ls -la $RDIR/nodes/worker-0/logs 2>/dev/null | head -n 20; "
    "for f in $(ls -t $RDIR/nodes/worker-0/logs/* 2>/dev/null | head -n 4); do "
    "  echo \"--- FILE: $f ---\"; "
    "  if [ -d \"$f\" ]; then ls -la \"$f\" | head -n 10; head -n 15 \"$f\"/launch.json \"$f\"/rank0.log 2>/dev/null | head -n 35; "
    "  else head -n 25 \"$f\" 2>/dev/null; fi; "
    "done; "
    "echo '===ROOTINFO_CHECK==='; "
    "env | grep -iE 'TILEXR|RANK_TABLE|HCCL|ASCEND' | head -n 20"
)
r = run_py(["exec", "--input", JOB, "--workers", "worker-0", "--timeout", "60", "--json", "--cmd", cmd], timeout=80)
res = {}
try:
    j = json.loads(r["out"])
    w0 = j["workers"][0] if j.get("workers") else {}
    res["w0_stdout"] = (w0.get("stdout") or "")[-5500:]
    res["w0_rc"] = w0.get("exit_code")
except Exception:
    res["raw"] = {"rc": r["rc"], "out": r["out"][-3000:], "err": r["err"][-1000:]}
print(json.dumps(res, ensure_ascii=False))
