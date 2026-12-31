import glob, json, os, re, shutil, subprocess, sys

SSH_HOST = "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
SSH_PORT = "31837"
JOB_NAME = "ma-job-438bc214-cfc9-4924-9c12-4203719058b2"
RUN_DIR = f"/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261231_144401_{JOB_NAME}"


def clean(s):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s.replace("\r\n", "\n").replace("\r", "\n"))


def find_key():
    home = os.path.expanduser("~")
    for k in sorted(glob.glob(os.path.join(home, ".ssh", "*public_huabei3_fp8*"))):
        if not k.endswith(".pub") and os.path.isfile(k):
            return k
    raise RuntimeError("SSH key not found")


def ssh_base(key_path):
    return [
        shutil.which("ssh"),
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=20",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-i", key_path, "-p", SSH_PORT, SSH_HOST,
    ]


def main():
    key_path = find_key()
    remote_py = r'''
import glob, json, os, subprocess, time

run_dir = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261231_144401_ma-job-438bc214-cfc9-4924-9c12-4203719058b2"
res_path = f"{run_dir}/summary/wave3_results.json"
out_base = f"{run_dir}/summary/wave3"

def is_running():
    p = subprocess.run(["bash", "-c", "ps -ef | grep run_wave3_full_pod.py | grep -v grep"], stdout=subprocess.PIPE, text=True)
    return bool(p.stdout.strip())

# Wait up to 360s while run_wave3_full_pod.py is still active, printing keepalive every 10s
t0 = time.time()
while time.time() - t0 < 360:
    if os.path.isfile(res_path):
        break
    if not is_running():
        time.sleep(2)
        break
    done_dirs = sorted(glob.glob(f"{out_base}/*"))
    print(f"WAIT_ALIVE elapsed={int(time.time()-t0)}s dirs={len(done_dirs)}", flush=True)
    time.sleep(10)

if os.path.isfile(res_path):
    data = json.load(open(res_path, encoding="utf-8"))
    print("WAVE3_COLLECTED=" + json.dumps(data, ensure_ascii=False))
else:
    # Summarize whatever completed per-case directories exist on disk
    partial = []
    for d in sorted(glob.glob(f"{out_base}/*")):
        if not os.path.isdir(d):
            continue
        name = os.path.basename(d)
        files = glob.glob(f"{d}/rank_*.json")
        rows = []
        for f in files:
            try:
                rows.append(json.load(open(f, encoding="utf-8")))
            except Exception:
                pass
        recv = [r for r in rows if r.get("recv_bytes_per_round", 0) > 0]
        spans = [r.get("span_goodput_GBps", r.get("e2e_goodput_GBps_median", 0.0)) for r in recv]
        partial.append({
            "name": name,
            "n_files": len(files),
            "n_recv": len(recv),
            "sum_GBps": round(sum(spans), 2),
            "avg_GBps": round(sum(spans)/len(spans), 2) if spans else 0.0,
            "min_GBps": round(min(spans), 2) if spans else 0.0,
            "max_GBps": round(max(spans), 2) if spans else 0.0,
        })
    print("WAVE3_PARTIAL=" + json.dumps({"running": is_running(), "cases": partial}, ensure_ascii=False))
'''
    p = subprocess.run(
        ssh_base(key_path) + ["python3 -u -"],
        input=remote_py.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=420,
    )
    so = clean(p.stdout.decode("utf-8", "replace"))
    se = clean(p.stderr.decode("utf-8", "replace"))
    if p.returncode != 0:
        sys.stderr.write(f"collect rc={p.returncode}\nso={so[-1000:]}\nse={se[-1000:]}\n")
        sys.exit(p.returncode)
    for ln in reversed(so.splitlines()):
        if ln.startswith(("WAVE3_COLLECTED=", "WAVE3_PARTIAL=")):
            print(ln[:60000])
            return
    sys.stderr.write("no output\n" + so[-1000:] + "\n")
    sys.exit(5)


if __name__ == "__main__":
    main()
