import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

JOB = "ma-job-359c3b01-2e43-43d9-ad9a-e6bc022c6bb6"
USER = "cbh"
SFS_WS = f"/mnt/sfsturbo/tilexr/workspaces/{USER}"
REPO_DIR = f"{SFS_WS}/repos/DeepGEMM-Ascend"
TMP_ROOT = f"/tmp/tilexr/{USER}/{JOB}"
SDK_PREFIX = "/mnt/sfsturbo/tilexr/workspaces/hapi-hzy/installs/tilexr-sdk"


def main():
    t0 = time.time()
    local_build = f"{TMP_ROOT}/build/pooled_full5"
    os.makedirs(local_build, exist_ok=True)
    build_cmd = (
        "set -euo pipefail; "
        "source /usr/local/Ascend/cann/set_env.sh 2>/dev/null || true; "
        "export ASCEND_HOME_PATH=/usr/local/Ascend/cann; "
        f"export TILEXR_PREFIX={SDK_PREFIX}; "
        f"bash {REPO_DIR}/tests/megamoe_pooled/run_full5_distributed.sh build {local_build}"
    )
    pb = subprocess.run(
        ["bash", "-c", build_cmd],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=240,
    )
    build_s = round(time.time() - t0, 2)
    build_ok = pb.returncode == 0
    published = []
    if build_ok:
        dst_dir = Path(REPO_DIR) / ".build" / "pooled_full5"
        dst_dir.mkdir(parents=True, exist_ok=True)
        for name in ("full5_distributed.o", "full5_distributed_profiled.o", "full5_distributed_host"):
            src = Path(local_build) / name
            tmp = dst_dir / f"{name}.tmp.{os.getpid()}"
            dst = dst_dir / name
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
            published.append((name, dst.stat().st_size))

    probe_path = Path(SFS_WS) / "probe_node.py"
    probe_code = (
        "import json, os, subprocess\n"
        "o = subprocess.check_output(['npu-smi', 'info'], text=True)\n"
        "procs = []\n"
        "for l in o.splitlines():\n"
        "    s = l.strip()\n"
        "    if s.startswith('|') and 'Ascend' not in s and 'Process' not in s and 'NPU' not in s and 'No running' not in s:\n"
        "        cols = [c.strip() for c in s.strip('|').split('|')]\n"
        "        if len(cols) >= 4 and cols[0].isdigit() and cols[1].isdigit() and cols[2]:\n"
        "            procs.append((int(cols[0]), int(cols[1]), cols[2], cols[3]))\n"
        "ri = json.load(open('/etc/hccl_rootinfo.json')) if os.path.exists('/etc/hccl_rootinfo.json') else {}\n"
        "rl = ri.get('rank_list', [])\n"
        "nid = rl[0]['level_list'][0].get('net_instance_id', '') if rl else ''\n"
        "ips = subprocess.check_output(['hostname', '-I'], text=True).strip().split()\n"
        "ip = next((x for x in ips if not x.startswith('127.')), '')\n"
        "print(json.dumps({'procs': len(procs), 'sample': procs[:2], 'nid': nid, 'ip': ip}))\n"
    )
    probe_path.write_text(probe_code, encoding="utf-8")

    def probe_worker(i):
        h = f"{JOB}-worker-{i}.{JOB}"
        cmd = f"ls {SFS_WS}/repos/DeepGEMM-Ascend/.build/pooled_full5 >/dev/null 2>&1 || true; python3 {probe_path}"
        if i == 0:
            p = subprocess.run(["bash", "-c", cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=20)
        else:
            p = subprocess.run(
                ["ssh", "-p", "2222", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=5", f"root@{h}", cmd],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=20,
            )
        out = p.stdout.strip()
        data = None
        for ln in reversed(out.splitlines()):
            if ln.strip().startswith("{"):
                try:
                    data = json.loads(ln.strip())
                    break
                except Exception:
                    pass
        return {"w": i, "rc": p.returncode, "data": data, "raw": "" if data else out[-200:]}

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        workers = list(ex.map(probe_worker, range(8)))

    sp_groups = {}
    try:
        hc = json.load(open("/user/config/jobstart_hccl.json"))
        for r in hc.get("rank_list", []):
            rid = r.get("rank_id")
            if rid is not None and rid % 8 == 0:
                nid = r["level_list"][0].get("net_instance_id", "")
                sp_groups.setdefault(nid, []).append(rid // 8)
    except Exception as e:
        sp_groups = {"err": str(e)}

    print(
        json.dumps(
            {
                "build_ok": build_ok,
                "build_rc": pb.returncode,
                "build_s": build_s,
                "published": published,
                "build_tail": pb.stdout[-1200:] if not build_ok else pb.stdout[-300:],
                "workers": workers,
                "sp_groups": sp_groups,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
