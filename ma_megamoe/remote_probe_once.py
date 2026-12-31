import concurrent.futures
import json
import os
from pathlib import Path
import shlex
import subprocess

JOB = "ma-job-359c3b01-2e43-43d9-ad9a-e6bc022c6bb6"
USER = "cbh"
SFS_WS = f"/mnt/sfsturbo/tilexr/workspaces/{USER}"
PROBE_PATH = f"{SFS_WS}/probe_node.py"


def worker_host(i: int) -> str:
    return f"{JOB}-worker-{i}.{JOB}"


def run_on_worker(i: int, sh_cmd: str, timeout: int = 20):
    if i == 0:
        p = subprocess.run(["bash", "-c", sh_cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout)
    else:
        p = subprocess.run(
            [
                "ssh", "-p", "2222", "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                "-o", "ConnectTimeout=6", f"root@{worker_host(i)}",
                "bash -c " + shlex.quote(sh_cmd),
            ],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout,
        )
    return p.returncode, p.stdout


def discover_superpods():
    level_groups = {}
    try:
        hc = json.load(open("/user/config/jobstart_hccl.json"))
        for r in hc.get("rank_list", []):
            rid = r.get("rank_id")
            if rid is not None and rid % 8 == 0:
                w = rid // 8
                for lv in r.get("level_list", []):
                    nl = lv.get("net_layer")
                    nid = lv.get("net_instance_id", "")
                    level_groups.setdefault(str(nl), {}).setdefault(nid, []).append(w)
    except Exception as e:
        return [[0, 1, 2, 3], [4, 5, 6, 7]], {"err": str(e)}

    for nl in sorted(level_groups.keys()):
        groups = [sorted(v) for v in level_groups[nl].values()]
        if len(groups) == 2 and all(len(g) == 4 for g in groups):
            groups.sort()
            return groups, level_groups
    return [[0, 1, 2, 3], [4, 5, 6, 7]], level_groups


def main():
    def one(i):
        rc, out = run_on_worker(i, f"python3 {PROBE_PATH}", timeout=20)
        data = None
        for ln in reversed(out.splitlines()):
            if ln.strip().startswith("{"):
                try:
                    data = json.loads(ln.strip())
                    break
                except Exception:
                    pass
        return {"w": i, "rc": rc, "data": data, "raw": "" if data else out[-200:]}

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        workers = list(ex.map(one, range(8)))

    groups, level_groups = discover_superpods()
    runs_dir = Path(SFS_WS) / "runs"
    existing_runs = sorted(p.name for p in runs_dir.iterdir() if p.is_dir()) if runs_dir.is_dir() else []
    print(json.dumps({"workers": workers, "groups": groups, "level_groups": level_groups, "existing_runs": existing_runs}, ensure_ascii=False))


if __name__ == "__main__":
    main()
