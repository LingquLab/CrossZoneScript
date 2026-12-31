#!/usr/bin/env python3
"""Scan ModelArts 359c3b01 worker-1..7 for strictly pure-idle NPUs; if found, run Step 0rev."""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys

ENTRY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = "32364"
ENTRY_USER = "root"
KEY_PAIR = "public_huabei3_fp8"
WIN_USER = "admin"
JOB_TAG = "359c3b01"
TRIALS = 7


def clean(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", "", s)


def find_key() -> pathlib.Path | None:
    for d in (
        pathlib.Path.home() / ".ssh",
        pathlib.Path.home() / "AppData" / "Local" / "CrossZone" / "credentials",
        pathlib.Path.home(),
    ):
        if not d.exists():
            continue
        for p in sorted(d.glob(f"{KEY_PAIR}*")):
            if p.is_file() and not p.name.endswith(".pub"):
                return p
    return None


REMOTE_PY = r"""import concurrent.futures, os, pathlib, re, shutil, socket, subprocess, sys

local_run = pathlib.Path("/tmp/tilexr/__WIN_USER__/ma-job-__JOB_TAG__/run")
win_user = "__WIN_USER__"
job_tag = "__JOB_TAG__"
trials = __TRIALS__

workers = [
    (1, "worker-1", "12.16.12.170"),
    (2, "worker-2", "12.16.49.73"),
    (3, "worker-3", "12.16.39.232"),
    (4, "worker-4", "12.16.13.232"),
    (5, "worker-5", "12.16.51.50"),
    (6, "worker-6", "12.16.52.67"),
    (7, "worker-7", "12.16.41.113"),
]

self_host_ip = os.environ.get("MA_CURRENT_HOST_IP", "")
self_ip = self_host_ip or os.environ.get("MA_CURRENT_IP", "")
ssh_conn = os.environ.get("SSH_CONNECTION", "").split()
conn_local_ip = ssh_conn[2] if len(ssh_conn) >= 4 else ""
self_port = int(ssh_conn[3]) if len(ssh_conn) >= 4 and ssh_conn[3].isdigit() else None
ma_job_name = os.environ.get("MA_JOB_NAME", "") or "ma-job-359c3b01-2e43-43d9-ad9a-e6bc022c6bb6"

cfg_hosts = {}
cur_alias = None
if os.path.isfile("/root/.ssh/config"):
    try:
        with open("/root/.ssh/config", "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split(None, 1)
                if len(parts) != 2:
                    continue
                k, v = parts[0].lower(), parts[1].strip()
                if k == "host":
                    cur_alias = v.split()[0]
                    cfg_hosts.setdefault(cur_alias, {})
                elif cur_alias and k in ("hostname", "port", "user"):
                    cfg_hosts[cur_alias][k] = v
    except OSError:
        pass

etc_hosts = []
if os.path.isfile("/etc/hosts"):
    try:
        with open("/etc/hosts", "r", encoding="utf-8", errors="replace") as f:
            etc_hosts = [
                ln.strip() for ln in f
                if ln.strip() and not ln.lstrip().startswith("#") and not ln.startswith(("127.", "::"))
            ][:64]
    except OSError:
        pass

vc_hosts = [
    h.strip()
    for h in (os.environ.get("VC_WORKER_HOSTS", "") or os.environ.get("MA_WORKER_HOSTS", "")).split(",")
    if h.strip()
]

known_ports = []
if self_port is not None:
    known_ports.append(self_port)
for info in cfg_hosts.values():
    p_str = str(info.get("port", ""))
    if p_str.isdigit() and int(p_str) not in known_ports:
        known_ports.append(int(p_str))
for dp in (2222, 22):
    if dp not in known_ports:
        known_ports.append(dp)

print(
    f"=== ENTRY_META host={os.uname().nodename} self_ip={self_ip} conn_ip={conn_local_ip} "
    f"self_port={self_port} vc_hosts={len(vc_hosts)} cfg_hosts={len(cfg_hosts)} ==="
)

def banner_ok(host, port, timeout=0.22):
    sock = socket.socket()
    sock.settimeout(timeout)
    try:
        sock.connect((host, port))
        return sock.recv(16).startswith(b"SSH-")
    except OSError:
        return False
    finally:
        sock.close()

def probe_ssh_port(host, start, end):
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
        for result in ex.map(lambda p: p if banner_ok(host, p, 0.2) else None, range(start, end + 1)):
            if result is not None:
                return result
    return None

def candidate_targets(idx, name, page_ip):
    cands = []
    def add(h):
        if h and h not in cands:
            cands.append(h)
    alias = f"ma-w{idx}"
    if alias in cfg_hosts and cfg_hosts[alias].get("hostname"):
        add(cfg_hosts[alias]["hostname"])
    if idx < len(vc_hosts):
        add(vc_hosts[idx])
        try:
            add(socket.gethostbyname(vc_hosts[idx]))
        except OSError:
            pass
    if ma_job_name:
        k8s_dns = f"{ma_job_name}-worker-{idx}.{ma_job_name}"
        try:
            add(socket.gethostbyname(k8s_dns))
        except OSError:
            pass
        add(k8s_dns)
    for hl in etc_hosts:
        pts = hl.split()
        if len(pts) >= 2 and any(name in tok or f"worker-{idx}" in tok for tok in pts[1:]):
            add(pts[0])
    add(page_ip)
    return alias if alias in cfg_hosts else None, cands

def resolve_endpoint(idx, name, page_ip):
    alias, cands = candidate_targets(idx, name, page_ip)
    if alias and cfg_hosts[alias].get("hostname") and str(cfg_hosts[alias].get("port", "")).isdigit():
        ch = cfg_hosts[alias]["hostname"]
        pt = int(cfg_hosts[alias]["port"])
        if banner_ok(ch, pt):
            return ch, pt, "ssh_config"
    for ch in cands:
        for pt in known_ports:
            if banner_ok(ch, pt):
                return ch, pt, "direct-port"
    scan_order = [page_ip, *[c for c in cands if c != page_ip]] if page_ip else cands
    for ch in scan_order:
        pt = probe_ssh_port(ch, 30000, 30200)
        if pt is None:
            pt = probe_ssh_port(ch, 30201, 31000)
        if pt is not None:
            return ch, pt, "banner-probe"
    return None, None, "not-found"

def parse_smi(smi_text):
    all_devs = []
    dev_util = {}
    dev_hbm = {}
    procs = {}
    in_proc = False
    seen_proc_hdr = False
    cur_dev = None
    for ln in smi_text.splitlines():
        if "Process id" in ln and "Process name" in ln:
            in_proc = True
            seen_proc_hdr = True
            continue
        if not in_proc:
            m = re.match(r"^\|\s*(\d+)\s*\|?\s*Ascend", ln)
            if m:
                cur_dev = int(m.group(1))
                all_devs.append(cur_dev)
                continue
            if cur_dev is not None and "/" in ln:
                # second line of NPU entry: | NA | util | mem | hbm_used / hbm_tot |
                m2 = re.search(r"\|\s*(\d+)\s+\d+\s*/\s*\d+\s+(\d+)\s*/\s*(\d+)\s*\|", ln)
                if m2:
                    dev_util[cur_dev] = int(m2.group(1))
                    dev_hbm[cur_dev] = (int(m2.group(2)), int(m2.group(3)))
                cur_dev = None
        else:
            if "No running processes found" in ln:
                continue
            m = re.match(r"^\|\s*(\d+)\b[^|]*\|\s*(\d+)\s*\|\s*([^|]+?)\s*\|", ln)
            if m:
                d = int(m.group(1))
                pid = m.group(2)
                pname = m.group(3).strip()
                procs.setdefault(d, []).append(f"{pname}({pid})")
    pure_idle = []
    if seen_proc_hdr:
        for d in all_devs:
            if d in procs:
                continue
            u = dev_util.get(d, 0)
            used, tot = dev_hbm.get(d, (0, 98304))
            if u == 0 and (used * 100 < max(1, tot) * 15):
                pure_idle.append(d)
    return all_devs, pure_idle, procs, dev_util, dev_hbm

def scan_worker(item):
    idx, name, page_ip = item
    target, port, method = resolve_endpoint(idx, name, page_ip)
    if not target or not port:
        return {"idx": idx, "name": name, "ip": page_ip, "ok": False, "err": f"endpoint_{method}"}
    cmd = [
        "ssh", "-n", "-p", str(port),
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        f"root@{target}",
        "echo __BEGIN__; hostname; npu-smi info; echo __MEM__; npu-smi info -t memory -i 0 2>&1 | grep -i Clock || true; echo __END__",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=25)
    if r.returncode != 0:
        err = " | ".join(r.stderr.strip().splitlines()[-2:])
        return {"idx": idx, "name": name, "ip": page_ip, "target": target, "port": port, "method": method, "ok": False, "err": f"ssh_rc={r.returncode}:{err}"}
    txt = r.stdout
    b_idx = txt.find("__BEGIN__")
    if b_idx >= 0:
        txt = txt[b_idx + len("__BEGIN__"):]
    e_idx = txt.find("__END__")
    if e_idx >= 0:
        txt = txt[:e_idx]
    m_idx = txt.find("__MEM__")
    smi_part = txt[:m_idx] if m_idx >= 0 else txt
    mem_part = txt[m_idx + len("__MEM__"):] if m_idx >= 0 else ""
    lines = [ln.strip() for ln in smi_part.splitlines() if ln.strip()]
    host = lines[0] if lines else ""
    all_devs, pure_idle, procs, dev_util, dev_hbm = parse_smi(smi_part)
    m_clk = re.search(r"HBM\s+Clock\s+Speed\(MHz\)\s*:\s*(\d+)", mem_part, re.I)
    hbm_mhz = int(m_clk.group(1)) if m_clk else -1
    pnames = sorted({p.split("(")[0] for plist in procs.values() for p in plist})
    max_util = max(dev_util.values()) if dev_util else -1
    hbm_vals = [v[0] for v in dev_hbm.values()]
    hbm_rng = f"{min(hbm_vals)}..{max(hbm_vals)}MB" if hbm_vals else "NA"
    return {
        "idx": idx, "name": name, "ip": page_ip, "target": target, "port": port,
        "method": method, "ok": True, "host": host, "hbm_mhz": hbm_mhz,
        "all": all_devs, "pure_idle": pure_idle, "busy_cnt": len(procs),
        "pnames": pnames, "max_util": max_util, "hbm_rng": hbm_rng,
    }

with concurrent.futures.ThreadPoolExecutor(max_workers=7) as ex:
    scan_results = list(ex.map(scan_worker, workers))

print("=== PEER_SCAN_BEGIN ===")
chosen = None
for res in sorted(scan_results, key=lambda x: x["idx"]):
    if not res["ok"]:
        print(f"SCAN {res['name']} ip={res['ip']} target={res.get('target')}:{res.get('port')} method={res.get('method')} OK=False err={res.get('err')}")
    else:
        print(
            f"SCAN {res['name']} ip={res['ip']} target={res['target']}:{res['port']} ({res['method']}) "
            f"host={res['host']} hbm_mhz={res['hbm_mhz']} all={len(res['all'])} pure_idle={res['pure_idle']} "
            f"busy_devs={res['busy_cnt']} max_util={res['max_util']}% hbm={res['hbm_rng']} procs={res['pnames']}"
        )
        if chosen is None and res["pure_idle"]:
            chosen = (res, res["pure_idle"][0])
print("=== PEER_SCAN_END ===")

if chosen is None:
    print("NO_PURE_IDLE_NPU_ACROSS_WORKERS_1_TO_7")
    sys.exit(0)

res, dev_id = chosen
print(f"=== SELECTED worker={res['name']} target={res['target']}:{res['port']} dev={dev_id} hbm_mhz={res['hbm_mhz']} ===")

# Ensure binaries exist on worker-0
bin_host = local_run / "mem_microbench_host"
bin_obj = local_run / "mem_microbench.o"
if not (bin_host.is_file() and bin_obj.is_file()):
    print("BINARIES_MISSING_ON_WORKER0_REBUILDING")
    src_dir = pathlib.Path(f"/tmp/tilexr/{win_user}/ma-job-{job_tag}/src")
    build_sh = (
        "set -euo pipefail\n"
        "if [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then source /usr/local/Ascend/cann-9.2.2/set_env.sh; "
        "elif [ -f /usr/local/Ascend/cann/set_env.sh ]; then source /usr/local/Ascend/cann/set_env.sh; "
        "else source /usr/local/Ascend/ascend-toolkit/set_env.sh; fi\n"
        f"cd '{src_dir}/ascend_a5_mem_microbench' && ./build.sh '{local_run}' '{src_dir}/deep_gemm_inc'\n"
    )
    rb = subprocess.run(["bash", "-s"], input=build_sh, capture_output=True, text=True, errors="replace", timeout=180)
    if rb.returncode != 0:
        print(f"REBUILD_FAILED rc={rb.returncode}\n{rb.stderr[-1200:]}")
        sys.exit(rb.returncode)

def find_nfs_mount():
    out = subprocess.check_output(["df", "-Th"], text=True, errors="replace")
    for ln in out.splitlines():
        parts = ln.split()
        if len(parts) >= 7 and parts[1] in ("nfs", "nfs4"):
            mp = parts[6]
            if os.access(mp, os.W_OK):
                return mp
    return None

nfs = find_nfs_mount()
peer_ssh = [
    "ssh", "-p", str(res["port"]),
    "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
    "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
    f"root@{res['target']}",
]

nfs_run_dir = None
if nfs:
    nfs_run_dir = pathlib.Path(nfs) / "tilexr" / "workspaces" / win_user / "runs" / f"a5_mem_bench_{job_tag}"
    nfs_run_dir.mkdir(parents=True, exist_ok=True)
    for fn in ("mem_microbench.o", "mem_microbench_host"):
        tmp = nfs_run_dir / f"{fn}.tmp"
        shutil.copy2(local_run / fn, tmp)
        tmp.replace(nfs_run_dir / fn)
    peer_bin_dir = str(nfs_run_dir)
else:
    peer_bin_dir = str(local_run)
    tar_cmd = subprocess.Popen(
        ["tar", "-cf", "-", "-C", str(local_run), "mem_microbench.o", "mem_microbench_host"],
        stdout=subprocess.PIPE,
    )
    untar_cmd = subprocess.run(
        peer_ssh + [f"mkdir -p '{peer_bin_dir}' && tar -xf - -C '{peer_bin_dir}'"],
        stdin=tar_cmd.stdout, capture_output=True, timeout=60,
    )
    tar_cmd.wait()
    if untar_cmd.returncode != 0:
        print(f"STAGE_BIN_FAILED rc={untar_cmd.returncode}")
        sys.exit(untar_cmd.returncode)

run_script = f'''set -euo pipefail
ls '{peer_bin_dir}' >/dev/null
if [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
    source /usr/local/Ascend/cann-9.2.2/set_env.sh
elif [ -f /usr/local/Ascend/cann/set_env.sh ]; then
    source /usr/local/Ascend/cann/set_env.sh
else
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
fi
echo "=== HW_ENV ==="
echo "WORKER={res['name']} HOST=$(hostname) IDLE_DEV={dev_id}"
npu-smi info -t board -i {dev_id} 2>&1 | grep -iE "Chip|Firmware|Software|Product" || true
npu-smi info -t memory -i {dev_id} 2>&1 | grep -iE "HBM|Clock|Capacity|DDR" | head -n 12 || true
npu-smi info -t common -i {dev_id} 2>&1 | grep -iE "HBM|Freq|Aicore" | head -n 12 || true
sha256sum '{peer_bin_dir}/mem_microbench.o' '{peer_bin_dir}/mem_microbench_host'
echo "=== STEP0REV_OUT ==="
'{peer_bin_dir}/mem_microbench_host' '{peer_bin_dir}/mem_microbench.o' {dev_id} --step 0rev --trials {trials}
'''

rr = subprocess.run(peer_ssh + ["bash -s"], input=run_script, capture_output=True, text=True, errors="replace", timeout=240)
if rr.returncode != 0:
    print(f"RUN_FAILED rc={rr.returncode}\nSTDERR:\n{rr.stderr[-1500:]}\nSTDOUT:\n{rr.stdout[-1500:]}")
    sys.exit(rr.returncode)

if nfs_run_dir:
    (nfs_run_dir / f"step0rev_{res['name']}_dev{dev_id}.txt").write_text(rr.stdout, encoding="utf-8")
print(rr.stdout)
"""


def main() -> int:
    key_file = find_key()
    if key_file is None:
        print("KEY_NOT_FOUND", file=sys.stderr)
        return 2

    entry_ssh = [
        "ssh", "-T",
        "-i", str(key_file),
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=30",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-p", ENTRY_PORT,
        f"{ENTRY_USER}@{ENTRY_HOST}",
    ]

    remote_code = (
        REMOTE_PY
        .replace("__WIN_USER__", WIN_USER)
        .replace("__JOB_TAG__", JOB_TAG)
        .replace("__TRIALS__", str(TRIALS))
    )

    r = subprocess.run(
        entry_ssh + ["python3 -"],
        input=remote_code.encode("utf-8"),
        capture_output=True,
        timeout=330,
    )
    so = clean(r.stdout.decode("utf-8", "ignore"))
    se = clean(r.stderr.decode("utf-8", "ignore"))
    if r.returncode != 0:
        print(f"REMOTE_RC={r.returncode}\nSTDERR:\n{se[-2000:]}\nSTDOUT:\n{so[-2000:]}", file=sys.stderr)
        return r.returncode
    idx = so.find("=== ENTRY_META")
    out = so[idx:] if idx >= 0 else so
    print(out[:15000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
