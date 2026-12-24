#!/usr/bin/env python3
"""Generic silent-SSH Stage 2 runner: real 16P cross-SP PanGu host-rdma (rdma_ndr) validation."""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import threading
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# One-shot TCP receiver on peer (accepts length-prefixed files with SHA-256 check)
PEER_RECV_PY = """import hashlib, json, socket, struct, sys
from pathlib import Path
port = int(sys.argv[1])
dst = Path(sys.argv[2])
nfiles = int(sys.argv[3])
dst.mkdir(parents=True, exist_ok=True)
srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("0.0.0.0", port))
srv.listen(1)
srv.settimeout(60)
conn, addr = srv.accept()
conn.settimeout(60)
def recvn(n):
    buf = bytearray()
    while len(buf) < n:
        ch = conn.recv(min(1 << 20, n - len(buf)))
        if not ch:
            raise EOFError("short read")
        buf.extend(ch)
    return bytes(buf)
done = []
for _ in range(nfiles):
    mlen = struct.unpack("!I", recvn(4))[0]
    meta = json.loads(recvn(mlen).decode("utf-8"))
    size = int(meta["size"])
    fp = dst / meta["name"]
    h = hashlib.sha256()
    rem = size
    with fp.open("wb") as f:
        while rem > 0:
            ch = conn.recv(min(1 << 20, rem))
            if not ch:
                raise EOFError("short body")
            f.write(ch)
            h.update(ch)
            rem -= len(ch)
    assert h.hexdigest() == meta["sha256"], f"sha mismatch {meta['name']}"
    done.append({"name": meta["name"], "size": size, "sha256": h.hexdigest()})
conn.sendall(json.dumps({"ok": True, "files": done}).encode("utf-8"))
conn.close()
srv.close()
print("RECV_OK", json.dumps(done))
"""

# One-shot TCP sender on cluster worker (pushes mr data files to peer)
WORKER_SEND_PY = """import hashlib, json, socket, struct, sys
from pathlib import Path
peer_ip = sys.argv[1]
port = int(sys.argv[2])
src = Path(sys.argv[3])
names = json.loads(sys.argv[4])
s = socket.create_connection((peer_ip, port), timeout=20)
s.settimeout(60)
for name in names:
    fp = src / name
    data = fp.read_bytes()
    meta = json.dumps({"name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}).encode("utf-8")
    s.sendall(struct.pack("!I", len(meta)) + meta + data)
resp = s.recv(65536).decode("utf-8", "replace")
s.close()
print("SEND_OK", resp)
"""

# One-shot TCP server on peer sending tar.gz of capture dir back to cluster worker
PEER_SEND_CAP_PY = """import io, socket, struct, sys, tarfile
from pathlib import Path
port = int(sys.argv[1])
cap = Path(sys.argv[2])
buf = io.BytesIO()
with tarfile.open(fileobj=buf, mode="w:gz") as tf:
    if cap.is_dir():
        for p in sorted(cap.rglob("*")):
            if p.is_file():
                tf.add(p, arcname=str(p.relative_to(cap)))
blob = buf.getvalue()
srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("0.0.0.0", port))
srv.listen(1)
srv.settimeout(60)
conn, _ = srv.accept()
conn.settimeout(60)
conn.sendall(struct.pack("!Q", len(blob)) + blob)
conn.close()
srv.close()
print("SCAP_OK", len(blob))
"""

WORKER_PULL_CAP_PY = """import io, json, socket, struct, sys, tarfile
from pathlib import Path
peer_ip = sys.argv[1]
port = int(sys.argv[2])
dst = Path(sys.argv[3])
s = socket.create_connection((peer_ip, port), timeout=20)
s.settimeout(60)
def recvn(n):
    b = bytearray()
    while len(b) < n:
        c = s.recv(min(1 << 20, n - len(b)))
        if not c: raise EOFError("short")
        b.extend(c)
    return bytes(b)
sz = struct.unpack("!Q", recvn(8))[0]
blob = recvn(sz)
s.close()
names = []
with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
    tf.extractall(dst)
    names = tf.getnames()
print("PCAP_OK", json.dumps({"bytes": sz, "count": len(names), "sample": names[:10]}))
"""

NODE_INFO_PY = """import json, os, subprocess
smi = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=10).stdout
idle = sum(1 for l in smi.splitlines() if "No running processes found in NPU" in l)
ips = subprocess.run(["ip", "-4", "-o", "addr", "show", "up"], capture_output=True, text=True, timeout=8).stdout.splitlines()
eth0 = ""
ens = []
for ln in ips:
    ps = ln.split()
    if len(ps) >= 4:
        iface, ip = ps[1], ps[3].split("/")[0]
        if iface == "eth0": eth0 = ip
        elif iface.startswith("ens"): ens.append(ip)
print("BNI")
print(json.dumps({"host": os.uname().nodename, "idle": idle, "eth0": eth0, "ens": ens[:8]}))
print("ENI")
"""

PICK_WORKER_PY = """import base64, concurrent.futures, json, subprocess, sys
cfg = json.loads(base64.b64decode(CFG_B64).decode("utf-8"))
ninfo = base64.b64decode(NINFO_B64).decode("utf-8")
wport = int(cfg["wport"])
def one(item):
    wi, ip = int(item[0]), item[1]
    av = ["python3", "-B", "-"] if wi == 0 else [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", str(wport),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "LogLevel=ERROR",
        f"root@{ip}", "python3 -B -",
    ]
    try:
        r = subprocess.run(av, input=ninfo, capture_output=True, text=True, timeout=18)
        so = (r.stdout or "").replace("\\r", "")
        if "BNI\\n" in so and "ENI" in so:
            return wi, ip, json.loads(so.split("BNI\\n", 1)[1].split("ENI", 1)[0].strip())
    except Exception:
        pass
    return wi, ip, {"idle": -1}
with concurrent.futures.ThreadPoolExecutor(max_workers=len(cfg["pool"])) as ex:
    rows = list(ex.map(one, cfg["pool"]))
free = [r for r in rows if r[2].get("idle") == 8]
if not free:
    print("BPW"); print(json.dumps({"aborted": "no_idle_worker", "seen": [[r[0], r[2].get("idle")] for r in rows]})); print("EPW"); sys.exit(0)
wi, wip, info = free[0]
print("BPW")
print(json.dumps({"idx": wi, "ip": wip, "info": info}))
print("EPW")
"""

LAUNCH_SH_TMPL = """set -uo pipefail
{source_line}
mkdir -p {plog_dir} {pycache_dir} {log_dir} {rt_dir} {run_dir}
rm -rf {cap_dir}
cd {psrc}
{unsets}
export PYTHONPATH={psrc}:"${{PYTHONPATH:-}}"
export PYTHONPYCACHEPREFIX={pycache_dir}
export ASCEND_PROCESS_LOG_PATH={plog_dir}
export RANK_TABLE_FILE={rt_file}
export HCCL_DETERMINISTIC=true
export TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1
export HCCL_WHITELIST_DISABLE=1
export GLOO_SOCKET_IFNAME=eth0
export HCCL_SOCKET_IFNAME=eth0
export CUDA_DEVICE_MAX_CONNECTIONS=1
cat <<'EOF_RT' > {rt_file}
{rt_json}
EOF_RT
cat <<'EOF_LP' > {launch_py}
import runpy, sys
import cann_ops_nn  # noqa: F401
import torch, torch_npu  # noqa: F401
assert hasattr(torch.ops.cann_ops_nn, 'swiglu_group'), 'cann_ops_nn.swiglu_group missing'
_orig_gdc = torch.cuda.get_device_capability
def _safe_gdc(device=None):
    res = _orig_gdc(device)
    return (0, 0) if res is None else res
torch.cuda.get_device_capability = _safe_gdc
if hasattr(torch, 'npu') and hasattr(torch.npu, 'get_device_capability'):
    _orig_ngdc = torch.npu.get_device_capability
    def _safe_ngdc(device=None):
        res = _orig_ngdc(device)
        return (0, 0) if res is None else res
    torch.npu.get_device_capability = _safe_ngdc
from PanGu.data_pipeline.tokenizer import tokenizer as _txr_tok
if hasattr(_txr_tok, '_NullTokenizer'):
    _NT = _txr_tok._NullTokenizer
    if not hasattr(_NT, 'unique_identifiers'):
        _NT.unique_identifiers = property(lambda self: {{'class': 'NullTokenizer', 'vocab_size': self.vocab_size}})
    if not hasattr(_NT, 'pad'):
        _NT.pad = property(lambda self: self._eos_id)
    if not hasattr(_NT, 'eos'):
        _NT.eos = property(lambda self: self._eos_id)
if hasattr(_txr_tok, 'TokenizerAdaptor'):
    _TA = _txr_tok.TokenizerAdaptor
    if not hasattr(_TA, 'pad'):
        _TA.pad = property(lambda self: getattr(self.tokenizer, 'pad', self.eod))
    if not hasattr(_TA, 'eos'):
        _TA.eos = property(lambda self: getattr(self.tokenizer, 'eos', self.eod))
sys.argv = ['PanGu.entrypoints.pretrain_omni'] + sys.argv[1:]
runpy.run_module('PanGu.entrypoints.pretrain_omni', run_name='__main__')
EOF_LP
export LD_PRELOAD="$(tilexr-straggler probe-lib)"
echo "ENV_BEGIN"
env | grep -E '^(LD_PRELOAD|TILEXR_|IBV_|RDMAV_|PANGU_TILEXR_|RANK_TABLE_FILE)' | sort || true
echo "ENV_END"
python3 -B -c "import os, json; from tilexr_straggler import _topology as t; rows=[t.local_row(r, 16, r%8) for r in range({r_start}, {r_end})]; print('TOPO_OK', json.dumps(rows))"
TOPO_RC=$?
if [ "$TOPO_RC" -ne 0 ]; then
    echo "__NODE_RC=$TOPO_RC"
    exit $TOPO_RC
fi
torchrun --nnodes=2 --nproc_per_node=8 --node_rank={node_rank} --master_addr={master_addr} --master_port={master_port} {launch_py} {pangu_args} >{log_file} 2>&1
RC=$?
echo "__NODE_RC=$RC"
exit $RC
"""

ANALYZE_MERGED_PY = """import json, struct, subprocess, sys
from pathlib import Path
cap = Path(sys.argv[1])
iters = int(sys.argv[2])
every = int(sys.argv[3])
from tilexr_straggler import hccl_probe_compact as hpc
magics, vers, hlens, shifts = set(), set(), set(), set()
closed_all = True
dropped = 0
total_bytes = 0
total_ops = 0
bad = []
clocks = {}
for r in range(16):
    rdir = cap / f"rank{r}"
    bins = sorted(rdir.glob("hccl_probe.*.bin")) if rdir.is_dir() else []
    if len(bins) != 1:
        bad.append(r); continue
    raw = bins[0].read_bytes()
    total_bytes += len(raw)
    magics.add(raw[:8].decode("ascii", "replace"))
    hv, hl = struct.unpack_from("<HH", raw, 8)
    vers.add(hv); hlens.add(hl)
    _, _, recs, st = hpc.read_compact(bins[0])
    shifts.add(st.get("time_shift"))
    if not st.get("closed"): closed_all = False
    dropped += int(st.get("dropped") or 0)
    total_ops += len(recs)
    cj = rdir / "clock.json"
    if cj.is_file():
        d = json.loads(cj.read_text(encoding="utf-8"))
        doms = d.get("domains", [])
        if r in (0, 1, 7, 8, 9, 15):
            clocks[str(r)] = {
                "error_ns": d.get("error_ns"),
                "reference": d.get("reference"),
                "timings_ns": d.get("timings_ns", {}),
                "domains": [
                    {k: dm.get(k) for k in ("level", "leader", "transport", "backend", "error_ns", "create_ns", "measure_ns", "destroy_ns")}
                    for dm in doms
                ],
            }
sampled_steps = max(1, iters // every)
an = subprocess.run(["tilexr-straggler", "analyze-hccl", str(cap), "--minimum-ns", "10000", "--marker-noise-ns", "1000"], capture_output=True, text=True, timeout=180)
pf_p = cap.parent / "merged.perfetto.json"
pf = subprocess.run(["tilexr-straggler", "export-perfetto", str(cap), "--output", str(pf_p)], capture_output=True, text=True, timeout=180)
pf_ok, pf_sz, pf_ev = False, 0, 0
if pf.returncode == 0 and pf_p.is_file():
    pf_sz = pf_p.stat().st_size
    obj = json.loads(pf_p.read_text(encoding="utf-8"))
    pf_ok = isinstance(obj, dict) and "traceEvents" in obj
    pf_ev = len(obj.get("traceEvents", [])) if pf_ok else 0
print("BEGIN_MA")
print(json.dumps({
    "bin_count": 16 - len(bad), "bad": bad, "magics": sorted(magics),
    "hdr_vers": sorted(vers), "hdr_lens": sorted(hlens), "shifts": sorted(x for x in shifts if x is not None),
    "closed_all": closed_all, "dropped_total": dropped, "total_bytes": total_bytes, "total_ops": total_ops,
    "b_per_op": round(total_bytes / total_ops, 3) if total_ops else None,
    "kib_per_rank_step": round(total_bytes / 16 / sampled_steps / 1024.0, 3),
    "clocks": clocks,
    "analyze_rc": an.returncode,
    "analyze_status": (json.loads(an.stdout).get("status") if an.returncode == 0 else None),
    "analyze_err": (an.stderr or "")[:300],
    "perfetto_rc": pf.returncode, "perfetto_valid": pf_ok, "perfetto_size": pf_sz, "perfetto_events": pf_ev,
}))
print("END_MA")
"""

UNSET_LIST = [
    "IBV_DRIVERS", "RDMAV_DRIVERS", "TILEXR_RDMA_MODE", "TILEXR_RDMA_FALLBACK_NDR",
    "TILEXR_RDMA_DEVICE", "TILEXR_RDMA_PORT", "TILEXR_RDMA_GID_INDEX", "TILEXR_RDMA_DB_MODE",
    "TILEXR_RDMA_DMA_MODE", "TILEXR_CLOCK_INTER_POD_BACKEND", "TILEXR_CLOCK_TRANSPORT",
    "TILEXR_COMM_ID", "TILEXR_IPC_PID_MODE", "TILEXR_CLOCK_DRIFT_TRACK",
    "TILEXR_CLOCK_DRIFT_WINDOW_US", "TILEXR_HCCL_PROBE_EVERY",
    "TILEXR_HCCL_PROBE_TIME_SHIFT", "TILEXR_HCCL_PROBE_FORMAT",
    "TILEXR_HCCL_PROBE_STEP_EVERY", "PANGU_TILEXR_CAPTURE_DIR",
]

PANGU_16P_ARGS = [
    "--num-layers", "6",
    "--hidden-size", "1024",
    "--num-attention-heads", "8",
    "--group-query-attention",
    "--num-query-groups", "4",
    "--ffn-hidden-size", "2816",
    "--seq-length", "1024",
    "--max-position-embeddings", "1024",
    "--micro-batch-size", "1",
    "--global-batch-size", "16",
    "--tensor-model-parallel-size", "2",
    "--pipeline-model-parallel-size", "2",
    "--sequence-parallel",
    "--use-distributed-optimizer",
    "--normalization", "RMSNorm",
    "--untie-embeddings-and-output-weights",
    "--position-embedding-type", "rope",
    "--rotary-base", "500000",
    "--tokenizer-type", "NullTokenizer",
    "--vocab-size", "32000",
    "--is-dataset-from-mr",
    "--simple-blend", "intra",
    "--skip-data-check",
    "--lr", "1e-4",
    "--min-lr", "1e-5",
    "--lr-decay-style", "cosine",
    "--weight-decay", "0.1",
    "--clip-grad", "1.0",
    "--eval-iters", "0",
    "--eval-interval", "1000",
    "--transformer-impl", "local",
    "--use-deter-comp",
    "--seed", "42",
    "--log-interval", "1",
]


def _clean(text: object, limit: int = 800) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def _build_v1_rt(r0_eth0: str, r0_ens: list[str], r0_sp: str, r1_eth0: str, r1_ens: list[str], r1_sp: str) -> str:
    def _devs(ens: list[str], fallback: str, base_rank: int):
        out = []
        for i in range(8):
            dip = ens[i] if i < len(ens) else fallback
            out.append({"device_id": str(i), "device_ip": dip, "rank_id": str(base_rank + i)})
        return out
    tbl = {
        "version": "1.0",
        "server_count": "2",
        "status": "completed",
        "super_pod_list": [
            {"super_pod_id": r0_sp, "server_list": [{"server_id": r0_eth0}]},
            {"super_pod_id": r1_sp, "server_list": [{"server_id": r1_eth0}]},
        ],
        "server_list": [
            {"server_id": r0_eth0, "host_ip": r0_eth0, "device": _devs(r0_ens, r0_eth0, 0)},
            {"server_id": r1_eth0, "host_ip": r1_eth0, "device": _devs(r1_ens, r1_eth0, 8)},
        ],
    }
    return json.dumps(tbl, indent=2)


def _ssh_base(ssh_bin: str, key_path: str, host: str, port: int, user: str) -> list[str]:
    return [
        ssh_bin, "-F", "none", "-T", "-i", key_path, "-p", str(port),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=10",
        "-o", "LogLevel=ERROR", f"{user}@{host}",
    ]


def _hop_wrap(w_idx: int, w_ip: str, wport: int, remote_cmd: str) -> str:
    if w_idx == 0:
        return remote_cmd
    return (
        f"ssh -F none -T -i /root/.ssh/id_rsa -p {wport} "
        "-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null "
        "-o BatchMode=yes -o ConnectTimeout=12 -o LogLevel=ERROR "
        f"root@{w_ip} {shlex.quote(remote_cmd)}"
    )


def _extract_native_logs(text: str) -> list[str]:
    keys = ("TileXR", "tilexr_", "IBV_DRIVERS", "RDMA", "rdma_ndr", "rdma_nda", "Host NDR", "libhrn5", "hrn5_", "fallback", "TOPO_OK")
    out = []
    for ln in text.splitlines():
        if any(k in ln for k in keys):
            if any(skip in ln for skip in ("sys.path:", "data_path", "tilexr_capture_dir", "tilexr_enabled", "tilexr_probe_step_every", "environ:")):
                continue
            out.append(ln.strip()[:220])
    return out[:25]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        host = args["entry_host"]
        key = args["key_path"]
        c_port = int(args["entry_port"])
        p_port = int(args["peer_port"])
        p_user = args["peer_user"]
        wport = int(args.get("wport", 2222))
        c_ssh = _ssh_base(ssh_bin, key, host, c_port, "root")
        p_ssh = _ssh_base(ssh_bin, key, host, p_port, p_user)
        res = {"run_tag": args["run_tag"]}

        # 1. Pick 1 idle cluster worker and inspect peer
        cfg_b64 = base64.b64encode(json.dumps({"pool": args["pool"], "wport": wport}).encode("utf-8")).decode("ascii")
        ninfo_b64 = base64.b64encode(NODE_INFO_PY.encode("utf-8")).decode("ascii")
        rw = subprocess.run(c_ssh + ["python3 -B -"], input=(f"CFG_B64={cfg_b64!r}\nNINFO_B64={ninfo_b64!r}\n" + PICK_WORKER_PY).encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN)
        wso = rw.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BPW\n" not in wso or "EPW" not in wso:
            sys.stdout.write(json.dumps({"aborted": "pick_worker_failed", "rc": rw.returncode, "err": _clean(rw.stderr.decode("utf-8", "replace"), 300)}) + "\n")
            return 0
        w_pick = json.loads(wso.split("BPW\n", 1)[1].split("EPW", 1)[0].strip())
        if w_pick.get("aborted"):
            sys.stdout.write(json.dumps(w_pick) + "\n")
            return 0
        rp = subprocess.run(p_ssh + ["python3 -B -"], input=NODE_INFO_PY.encode("utf-8"), capture_output=True, timeout=30, creationflags=NO_WIN)
        pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BNI\n" not in pso or "ENI" not in pso:
            sys.stdout.write(json.dumps({"aborted": "peer_check_failed", "rc": rp.returncode}) + "\n")
            return 0
        p_info = json.loads(pso.split("BNI\n", 1)[1].split("ENI", 1)[0].strip())
        res["worker"] = w_pick
        res["peer"] = p_info
        if p_info.get("idle") != 8:
            res["aborted"] = "peer_not_idle"
            sys.stdout.write(json.dumps(res) + "\n")
            return 0

        w_idx, w_ip = int(w_pick["idx"]), w_pick["ip"]
        w_eth0 = w_pick["info"]["eth0"]
        w_ens = w_pick["info"]["ens"]
        p_eth0 = p_info["eth0"]
        p_ens = p_info["ens"]
        xfer_port = int(args.get("xfer_port", 39188))
        master_port = int(args.get("master_port", 29961))

        # 2. Direct LAN transfer of mr data files (cluster -> peer) with SHA-256 verification
        p_ddir = f"{args['peer_ws']}/mock_mr_data_dir"
        c_ddir = f"{args['cluster_ws']}/mock_mr_data_dir"
        recv_holder = {}
        def _peer_recv():
            cmd = f"python3 -B - {xfer_port} {shlex.quote(p_ddir)} 2"
            r = subprocess.run(p_ssh + [cmd], input=PEER_RECV_PY.encode("utf-8"), capture_output=True, timeout=90, creationflags=NO_WIN)
            recv_holder["rc"] = r.returncode
            recv_holder["out"] = _clean(r.stdout.decode("utf-8", "replace"), 400)
            recv_holder["err"] = _clean(r.stderr.decode("utf-8", "replace"), 300)
        tr = threading.Thread(target=_peer_recv)
        tr.start()
        import time
        time.sleep(1.5)
        names_json = json.dumps(["data_rank_0_step_0.bin", "data_rank_0_step_0.idx"])
        snd_wrap = (
            "import base64, subprocess, sys\n"
            f"code = base64.b64decode({base64.b64encode(WORKER_SEND_PY.encode('utf-8')).decode('ascii')!r})\n"
            f"p = subprocess.run([sys.executable, '-B', '-', {p_eth0!r}, {str(xfer_port)!r}, {c_ddir!r}, {names_json!r}], input=code, capture_output=True, timeout=60)\n"
            "print((p.stdout or b'').decode('utf-8','replace'))\n"
            "sys.stderr.write((p.stderr or b'').decode('utf-8','replace'))\n"
            "sys.exit(p.returncode)\n"
        )
        rs = subprocess.run(c_ssh + [_hop_wrap(w_idx, w_ip, wport, "python3 -B -")], input=snd_wrap.encode("utf-8"), capture_output=True, timeout=90, creationflags=NO_WIN)
        tr.join(timeout=30)
        res["data_xfer"] = {"send_rc": rs.returncode, "send_out": _clean(rs.stdout.decode("utf-8", "replace"), 250), "recv": recv_holder}
        if rs.returncode != 0 or recv_holder.get("rc") != 0:
            res["aborted"] = "data_xfer_failed"
            sys.stdout.write(json.dumps(res) + "\n")
            return 0

        # 3. Quick reverse TCP test (peer -> worker) on eth0 AND ens0f0 to assign node_rank=0 cleanly
        rev_port = master_port + 1
        def _probe_p_to_w(target_ip, port):
            holder = {"ok": False}
            def _w_listen():
                try:
                    code = f"import socket; s=socket.socket(); s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1); s.bind(('0.0.0.0',{port})); s.listen(1); s.settimeout(12); c,_=s.accept(); d=c.recv(16); c.sendall(b'OK:'+d); c.close(); s.close(); print('L_OK')"
                    r = subprocess.run(c_ssh + [_hop_wrap(w_idx, w_ip, wport, f"python3 -B -c {shlex.quote(code)}")], capture_output=True, text=True, timeout=22, creationflags=NO_WIN)
                    holder["w_rc"] = r.returncode
                except Exception as ex:
                    holder["w_err"] = _clean(ex, 120)
            tl = threading.Thread(target=_w_listen); tl.start()
            time.sleep(1.5)
            try:
                p_probe = f"import socket; s=socket.create_connection(({target_ip!r},{port}),timeout=6); s.sendall(b'HI'); print(s.recv(16)); s.close()"
                rp_rev = subprocess.run(p_ssh + [f"python3 -B -c {shlex.quote(p_probe)}"], capture_output=True, text=True, timeout=18, creationflags=NO_WIN)
                holder["ok"] = (rp_rev.returncode == 0 and "OK:HI" in (rp_rev.stdout or ""))
                holder["p_err"] = _clean(rp_rev.stderr, 120)
            except Exception as ex:
                holder["p_err"] = _clean(ex, 120)
            tl.join(timeout=8)
            return holder
        rev_eth0 = _probe_p_to_w(w_eth0, rev_port)
        rev_ens = _probe_p_to_w(w_ens[0], rev_port + 2) if w_ens else {"ok": False}
        res["tcp_p_to_w_eth0"] = rev_eth0
        res["tcp_p_to_w_ens0"] = rev_ens

        # Assign node_rank=0 strictly to the reachable listener!
        # If peer->worker eth0 fails, peer MUST be node_rank=0 (ranks 0..7) and worker node_rank=1 (ranks 8..15).
        peer_is_master = not rev_eth0["ok"]
        if peer_is_master:
            master_addr = p_eth0
            rt_json = _build_v1_rt(p_eth0, p_ens, args["sp1_id"], w_eth0, w_ens, args["sp0_id"])
            c_nr, c_rs, c_re = 1, 8, 16
            p_nr, p_rs, p_re = 0, 0, 8
        else:
            master_addr = w_eth0
            rt_json = _build_v1_rt(w_eth0, w_ens, args["sp0_id"], p_eth0, p_ens, args["sp1_id"])
            c_nr, c_rs, c_re = 0, 0, 8
            p_nr, p_rs, p_re = 1, 8, 16
        res["peer_is_master"] = peer_is_master
        res["master_addr"] = master_addr

        # 4. Launch 16P PanGu on BOTH nodes simultaneously with clean abort & zero stderr leaks
        iters = int(args.get("iters", 10))
        every = int(args.get("every", 1))
        run_tag = args["run_tag"]
        c_run = f"{args['cluster_ws']}/runs/{run_tag}"
        p_run = f"{args['peer_ws']}/runs/{run_tag}"
        c_tmp = f"{args['cluster_tmp']}/{run_tag}"
        p_tmp = f"{args['peer_tmp']}/{run_tag}"
        unsets = "\n".join(f"unset {k} || true" for k in UNSET_LIST)

        def _make_sh(psrc, ddir, run_dir, tmp_dir, node_rank, r_start, r_end, source_line):
            pargs = list(PANGU_16P_ARGS) + [
                "--data-path", ddir,
                "--train-iters", str(iters),
                "--enable-tilexr",
                "--tilexr-capture-dir", f"{run_dir}/capture",
                "--tilexr-probe-step-every", str(every),
            ]
            arg_str = " ".join(shlex.quote(x) for x in pargs)
            return LAUNCH_SH_TMPL.format(
                source_line=source_line,
                plog_dir=shlex.quote(f"{tmp_dir}/plog"),
                pycache_dir=shlex.quote(f"{tmp_dir}/pycache"),
                log_dir=shlex.quote(f"{run_dir}/logs"),
                rt_dir=shlex.quote(run_dir),
                run_dir=shlex.quote(run_dir),
                cap_dir=shlex.quote(f"{run_dir}/capture"),
                psrc=shlex.quote(psrc),
                unsets=unsets,
                rt_file=shlex.quote(f"{run_dir}/ranktable_v1_crosssp.json"),
                rt_json=rt_json,
                launch_py=shlex.quote(f"{tmp_dir}/launch_omni.py"),
                r_start=r_start, r_end=r_end,
                node_rank=node_rank,
                master_addr=master_addr,
                master_port=master_port,
                pangu_args=arg_str,
                log_file=shlex.quote(f"{run_dir}/logs/node{node_rank}.log"),
            )

        c_src = "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true"
        p_src = "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true"
        sh_c = _make_sh(f"{args['cluster_ws']}/pangu-source", c_ddir, c_run, c_tmp, c_nr, c_rs, c_re, c_src)
        sh_p = _make_sh(f"{args['peer_ws']}/pangu-source", p_ddir, p_run, p_tmp, p_nr, p_rs, p_re, p_src)

        out_nodes = {}
        tmo = int(args.get("round_timeout", 240))
        def _kill_remote(is_peer):
            kcmd = f"pkill -9 -f '[l]aunch_omni.py' || true; pkill -9 -f '[t]orchrun.*{run_tag}' || true"
            try:
                if is_peer:
                    subprocess.run(p_ssh + [kcmd], capture_output=True, timeout=12, creationflags=NO_WIN)
                else:
                    subprocess.run(c_ssh + [_hop_wrap(w_idx, w_ip, wport, kcmd)], capture_output=True, timeout=12, creationflags=NO_WIN)
            except Exception:
                pass
        def _run_one(key_k, cmd_argv, sh_body, is_peer):
            try:
                r = subprocess.run(cmd_argv, input=sh_body.encode("utf-8"), capture_output=True, timeout=tmo, creationflags=NO_WIN)
                so = r.stdout.decode("utf-8", "replace").replace("\r", "")
                m = re.search(r"__NODE_RC=(\d+)", so)
                env_s = so.split("ENV_BEGIN", 1)[1].split("ENV_END", 1)[0].strip().splitlines() if "ENV_BEGIN" in so and "ENV_END" in so else []
                out_nodes[key_k] = {"rc": int(m.group(1)) if m else r.returncode, "env": env_s[:10], "topo_ok": "TOPO_OK" in so, "stdout_tail": _clean(so[-400:], 400), "stderr_tail": _clean(r.stderr.decode("utf-8", "replace")[-250:], 250)}
            except subprocess.TimeoutExpired:
                _kill_remote(is_peer)
                out_nodes[key_k] = {"rc": 124, "timeout": True}
            except Exception as ex:
                _kill_remote(is_peer)
                out_nodes[key_k] = {"rc": -1, "err": _clean(ex, 200)}
        t0 = time.monotonic()
        tc = threading.Thread(target=_run_one, args=("cluster", c_ssh + [_hop_wrap(w_idx, w_ip, wport, "bash -s")], sh_c, False))
        tp = threading.Thread(target=_run_one, args=("peer", p_ssh + ["bash -s"], sh_p, True))
        tc.start(); tp.start()
        tc.join(timeout=tmo + 25); tp.join(timeout=tmo + 25)
        res["wall_s"] = round(time.monotonic() - t0, 2)
        res["nodes"] = out_nodes

        # 5. Collect logs & native TileXR lines from both nodes
        log_grab_py = (
            "import json, re, sys\n"
            "from pathlib import Path\n"
            "p = Path(sys.argv[1])\n"
            "t = p.read_text(encoding='utf-8', errors='replace') if p.is_file() else ''\n"
            "ls = t.splitlines()\n"
            "losses = {}\n"
            "for l in ls:\n"
            "    m = re.search(r'iteration\\s+(\\d+)\\s*/', l)\n"
            "    ml = re.search(r'lm loss\\s*:\\s*([0-9.eE+-]+)', l)\n"
            "    if m and ml:\n"
            "        losses[m.group(1)] = ml.group(1)\n"
            "errs = [l.strip()[:200] for l in ls if any(k in l for k in ('Error','Exception','ERROR','ERR99999','Traceback'))][-8:]\n"
            "skips = ('environ:','LD_PRELOAD','tilexr_capture_dir','tilexr_enabled','tilexr_probe','data_path','sys.path')\n"
            "keys = ('TileXR','tilexr_','IBV_DRIVERS','rdma_ndr','rdma_nda','Host NDR','libhrn5','hrn5_','fallback','NDR','NDA','FunctionLoader')\n"
            "txr = [l.strip()[:220] for l in ls if any(k in l for k in keys) and not any(s in l for s in skips)][:25]\n"
            "print('BL')\n"
            "print(json.dumps({'lines':len(ls),'losses':losses,'errs':errs,'txr':txr,'tail':t[-600:]}))\n"
            "print('EL')\n"
        )
        rc_lg = subprocess.run(c_ssh + [_hop_wrap(w_idx, w_ip, wport, f"python3 -B - {shlex.quote(c_run + f'/logs/node{c_nr}.log')}")], input=log_grab_py, capture_output=True, text=True, timeout=30, creationflags=NO_WIN)
        rp_lg = subprocess.run(p_ssh + [f"python3 -B - {shlex.quote(p_run + f'/logs/node{p_nr}.log')}"], input=log_grab_py, capture_output=True, text=True, timeout=30, creationflags=NO_WIN)
        for key_n, proc_r in (("log_cluster", rc_lg), ("log_peer", rp_lg)):
            so = (proc_r.stdout or "").replace("\r", "")
            res[key_n] = json.loads(so.split("BL\n", 1)[1].split("EL", 1)[0].strip()) if "BL\n" in so and "EL" in so else {"rc": proc_r.returncode, "err": _clean(proc_r.stderr, 200)}

        # 6. If both succeeded, pull peer capture to cluster, merge, and analyze 16P
        if out_nodes.get("cluster", {}).get("rc") == 0 and out_nodes.get("peer", {}).get("rc") == 0:
            cap_port = xfer_port + 2
            merged_dir = f"{c_run}/capture"
            ps_holder = {}
            def _p_send_cap():
                r = subprocess.run(p_ssh + [f"python3 -B - {cap_port} {shlex.quote(p_run + '/capture')}"], input=PEER_SEND_CAP_PY.encode("utf-8"), capture_output=True, timeout=90, creationflags=NO_WIN)
                ps_holder["rc"] = r.returncode
                ps_holder["out"] = _clean(r.stdout.decode("utf-8", "replace"), 200)
            ts = threading.Thread(target=_p_send_cap)
            ts.start()
            time.sleep(1.5)
            pull_wrap = (
                "import base64, subprocess, sys\n"
                f"code = base64.b64decode({base64.b64encode(WORKER_PULL_CAP_PY.encode('utf-8')).decode('ascii')!r})\n"
                f"p = subprocess.run([sys.executable, '-B', '-', {p_eth0!r}, {str(cap_port)!r}, {merged_dir!r}], input=code, capture_output=True, timeout=60)\n"
                "print((p.stdout or b'').decode('utf-8','replace'))\n"
                "sys.exit(p.returncode)\n"
            )
            rp_pull = subprocess.run(c_ssh + [_hop_wrap(w_idx, w_ip, wport, "python3 -B -")], input=pull_wrap.encode("utf-8"), capture_output=True, timeout=90, creationflags=NO_WIN)
            ts.join(timeout=20)
            res["cap_pull"] = {"send": ps_holder, "pull_rc": rp_pull.returncode, "pull_out": _clean(rp_pull.stdout.decode("utf-8", "replace"), 250)}
            ma_wrap = (
                "import base64, subprocess, sys\n"
                f"code = base64.b64decode({base64.b64encode(ANALYZE_MERGED_PY.encode('utf-8')).decode('ascii')!r})\n"
                f"p = subprocess.run([sys.executable, '-B', '-', {merged_dir!r}, {str(iters)!r}, {str(every)!r}], input=code, capture_output=True, timeout=240)\n"
                "print((p.stdout or b'').decode('utf-8','replace'))\n"
                "sys.stderr.write((p.stderr or b'').decode('utf-8','replace'))\n"
            )
            ma_cmd = _hop_wrap(w_idx, w_ip, wport, "bash -lc 'source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true; python3 -B -'") if w_idx != 0 else "python3 -B -"
            rma = subprocess.run(c_ssh + [ma_cmd], input=ma_wrap.encode("utf-8"), capture_output=True, timeout=260, creationflags=NO_WIN)
            mso = rma.stdout.decode("utf-8", "replace").replace("\r", "")
            if "BEGIN_MA\n" in mso and "END_MA" in mso:
                res["merged_analysis"] = json.loads(mso.split("BEGIN_MA\n", 1)[1].split("END_MA", 1)[0].strip())
            else:
                res["merged_analysis_err"] = {"rc": rma.returncode, "err": _clean(rma.stderr.decode("utf-8", "replace"), 400)}

        # 7. Post-run idle & /proc check on both hosts
        post_py = (
            "import json, os, subprocess\n"
            "smi = subprocess.run(['npu-smi','info'], capture_output=True, text=True, timeout=10).stdout\n"
            "idle = sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
            "me = os.getpid()\n"
            "left = []\n"
            "for p in os.listdir('/proc'):\n"
            "    if not p.isdigit() or int(p) == me:\n"
            "        continue\n"
            "    try:\n"
            "        c = open(f'/proc/{p}/cmdline','rb').read().decode('utf-8','replace')\n"
            "    except OSError:\n"
            "        continue\n"
            "    if any(k in c for k in ('pretrain_omni','launch_omni','torchrun')):\n"
            "        left.append(int(p))\n"
            "print('BPO')\n"
            "print(json.dumps({'idle':idle,'leftover':left}))\n"
            "print('EPO')\n"
        )
        rc_po = subprocess.run(c_ssh + [_hop_wrap(w_idx, w_ip, wport, "python3 -B -")], input=post_py, capture_output=True, text=True, timeout=25, creationflags=NO_WIN)
        rp_po = subprocess.run(p_ssh + ["python3 -B -"], input=post_py, capture_output=True, text=True, timeout=25, creationflags=NO_WIN)
        res["post_worker"] = json.loads((rc_po.stdout or "").replace("\r", "").split("BPO\n", 1)[1].split("EPO", 1)[0].strip()) if "BPO\n" in (rc_po.stdout or "") else {"rc": rc_po.returncode}
        res["post_peer"] = json.loads((rp_po.stdout or "").replace("\r", "").split("BPO\n", 1)[1].split("EPO", 1)[0].strip()) if "BPO\n" in (rp_po.stdout or "") else {"rc": rp_po.returncode}

        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
