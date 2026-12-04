#!/usr/bin/env python3
"""读取绿区 PC16 清单，检查 SSH、CANN、MPI 和空闲 NPU。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
from pathlib import Path
import re
import shlex
import sys

INVENTORY = Path(r"D:\project\moegaMoePod\环境信息\环境信息.md")
REMOTE = r"""
import json,os,pathlib,re,shutil,subprocess
root = pathlib.Path('/usr/local/Ascend')
toolkits = {}
for path in (root/'ascend-toolkit/latest',root/'cann/latest',*sorted(root.glob('cann-*'))):
    if not path.is_dir() or str(path.resolve()) in toolkits:
        continue
    fields = {}
    for name in ('version.info','version.cfg'):
        f = path/name
        if f.is_file():
            fields[name] = [s[:100] for s in f.read_text(errors='replace').splitlines()
                            if re.match(r'\s*(?:version|runtime_version|version_dir)\s*=',s,re.I)][:4]
    toolkits[str(path.resolve())] = fields
mpi = {}
for name in ('mpiexec','hydra_pmi_proxy'):
    mpi[name] = shutil.which(name) or next((str(p) for p in (
        pathlib.Path('/home/anaconda3/bin')/name,pathlib.Path('/usr/bin')/name) if os.access(p,os.X_OK)),None)
def run(args):
    try:
        p = subprocess.run(args,capture_output=True,text=True,timeout=6,env={**os.environ,'LC_ALL':'C'})
        return p.returncode,p.stdout
    except (OSError,subprocess.TimeoutExpired):
        return None,''
def occupancy(device):
    rc,s = run(['npu-smi','info','-t','proc-mem','-i',str(device)])
    exact = re.search(r'^\s*NPU ID\s*:\s*'+str(device)+r'[ \t]*$',s,re.M)
    process = re.search(r'Process id\s*:',s,re.I)
    empty = 'No process in device.' in s
    return {'device':device,'query_exit':rc,
            'state':('busy' if process and not empty else 'idle' if empty and not process else 'unknown')
                    if rc==0 and exact else 'unknown'}
rc, listing = run(['npu-smi','info','-l'])
ids = sorted({int(x) for x in re.findall(r'(?im)^\s*NPU ID\s*:\s*(\d+)\s*$',listing)})
if not ids:
    ids = list(range(4))
from concurrent.futures import ThreadPoolExecutor
with ThreadPoolExecutor(max_workers=4) as pool:
    cards = list(pool.map(occupancy, ids[:16]))
print(json.dumps({'toolkits':toolkits,'mpi':mpi,'cmake':bool(shutil.which('cmake')),
                  'urma_device_count':len(list(pathlib.Path('/dev').glob('uburma*'))),
                  'urma_library':any(p.is_file() for p in (
                      pathlib.Path('/usr/lib64/liburma.so'),
                      pathlib.Path('/usr/lib/aarch64-linux-gnu/liburma.so'),
                      root/'driver/lib64/liburma.so',root/'driver/lib64/driver/liburma.so')),
                  'npu_list_exit':rc,'cards':cards}))
"""


def credentials():
    raw = INVENTORY.read_bytes()
    if len(raw) > 131072:
        raise ValueError("INVENTORY_TOO_LARGE")
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw.decode("gb18030")
    hosts = []
    values = {"user": set(), "password": set(), "port": set()}
    group = ""
    names = {"user": "用户名|用户|账号|帐号|账户|username|user",
             "password": "密码|口令|password|passwd|pwd", "port": "端口|port"}
    for line in content.splitlines():
        line = line.strip()
        if re.match(r"^\s*(?:【|#{1,6}\s+).*(?:PC.?16|POD|A5.?1D)", line, re.I):
            group = "pc16" if re.search(r"PC[-_ ]?16", line, re.I) else ""
        elif line.startswith("【"):
            group = ""
        if group != "pc16":
            continue
        line = re.sub(r"^\s*[-*]\s+", "", line)
        if line.startswith("|"):
            cells = [v.strip() for v in line.strip("|").split("|")]
            if len(cells) == 2:
                line = ":".join(cells)
        for key, aliases in names.items():
            match = re.fullmatch(r"[*\x60]*(?:" + aliases + r")[*\x60]*(?:\s*[:：=]\s*|\s+)(.+?)", line, re.I)
            if match:
                values[key].add(match[1].strip().strip("\x60"))
                break
        else:
            for address in re.findall(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])", line):
                host = str(ipaddress.IPv4Address(address))
                if host not in hosts:
                    hosts.append(host)
    if not hosts or len(values["user"]) != 1 or len(values["password"]) != 1 or len(values["port"]) > 1:
        raise ValueError("PC16_INVENTORY_INCOMPLETE")
    port = int(next(iter(values["port"]), "22"))
    if not 1 <= port <= 65535:
        raise ValueError("PC16_INVALID_PORT")
    return hosts, next(iter(values["user"])), next(iter(values["password"])), port


def connect(host, user, password, port):
    import paramiko
    client = paramiko.SSHClient()
    known = Path.home() / ".ssh" / "known_hosts"
    if known.is_file():
        client.load_host_keys(str(known))
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(host, port=port, username=user, password=password, look_for_keys=False,
                       allow_agent=False, timeout=10, banner_timeout=10, auth_timeout=20)
    except Exception:
        client.close()
        raise
    return client


def probe(index, host, user, password, port):
    try:
        with connect(host, user, password, port) as client:
            cmd = shlex.join(["timeout", "-k", "3", "60", "python3", "-c", REMOTE])
            stdin, out, err = client.exec_command(cmd, timeout=70)
            stdin.close()
            raw, errors = out.read(24000), err.read(4096)
            code = out.channel.recv_exit_status()
            if code or errors:
                return {"index": index, "probe_exit": code, "stderr_bytes": len(errors)}
            return {"index": index, "ssh": "authenticated", **json.loads(raw)}
    except Exception as exc:
        return {"index": index, "error_type": type(exc).__name__}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path)
    options = parser.parse_args()
    params = json.loads(options.args_file.read_text(encoding="utf-8")) if options.args_file else {}
    requested = params.get("hosts")
    previous = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(previous / "urma-bench" / "ssh-deps"))
    try:
        hosts, user, password, port = credentials()
    except Exception as exc:
        print(json.dumps({"stage": "pc16_inventory", "error_type": type(exc).__name__,
                          "detail": str(exc) if type(exc) is ValueError and str(exc).startswith("PC16_") else None}))
        return
    targets = [(i, host) for i, host in enumerate(hosts[:4])]
    if requested is not None:
        if (not isinstance(requested, list) or len(requested) != 2 or
                any(not isinstance(host, str) or host not in hosts for host in requested) or requested[0] == requested[1]):
            print(json.dumps({"stage": "pc16_inventory", "status": "REQUESTED_PAIR_NOT_IN_PC16_INVENTORY"}))
            return
        targets = [(hosts.index(host), host) for host in requested]
    with ThreadPoolExecutor(max_workers=len(targets)) as pool:
        tasks = [pool.submit(probe, i, host, user, password, port) for i, host in targets]
        report = {"stage": "pc16_preflight", "inventory_hosts": len(hosts), "hosts": [task.result() for task in tasks]}
    (Path.cwd() / "pc16-preflight.json").write_text(json.dumps(report), encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
