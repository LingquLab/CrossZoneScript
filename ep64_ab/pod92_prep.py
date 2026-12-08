#!/usr/bin/env python3
"""CPU-only inspection and preparation on the 141.61.92.x EP64 Pod (never runs NPU workloads)."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import time

from ssh_util import load_paramiko, load_pod_credentials

POD92_HOSTS = [
    "141.61.92.183",
    "141.61.92.179",
    "141.61.92.187",
    "141.61.92.191",
    "141.61.92.219",
    "141.61.92.223",
    "141.61.92.227",
    "141.61.92.231",
]
POD92_DATA_HOSTS = [
    "173.27.4.183",
    "173.27.40.179",
    "173.27.4.187",
    "173.27.4.191",
    "173.27.4.219",
    "173.27.4.223",
    "173.27.4.227",
    "173.27.4.231",
]
HANDOVER_DIR = "/var/tmp/megamoe_v43_bundle_d6ecda16"
CONTAINER_NAME = "deepep_test"


def load_root_password():
    base = Path(r"D:\project\moegaMoePod\环境信息")
    candidates = [base / "环境信息.md"] + sorted(p for p in base.rglob("*") if p.is_file() and p.suffix.lower() in (".md", ".txt"))
    seen = set()
    user, password = "root", None
    for path in candidates:
        if not path.is_file() or str(path) in seen:
            continue
        seen.add(str(path))
        raw = path.read_bytes()
        text = None
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            continue
        for line in text.splitlines():
            s = line.strip()
            um = re.match(r"^(?:用户名|用户|账号|帐号|username)\s*[:：=]?\s*(\S+)\s*$", s, re.I)
            pm = re.match(r"^(?:密码|口令|password|passwd)\s*[:：=]?\s*(.+?)\s*$", s, re.I)
            if um:
                user = um.group(1)
            elif pm:
                password = pm.group(1)
            else:
                # Also handle inline "root / xxx" or "密码：xxx" inside markdown tables or prose
                pm2 = re.search(r"(?:密码|口令|password|passwd)\s*[:：=]\s*([^\s|]+)", s, re.I)
                if pm2 and not password:
                    password = pm2.group(1)
        if password:
            break
    if not password:
        raise ValueError("POD92_PASSWORD_NOT_FOUND")
    return user, password


def ssh_connect_host(host, user, password, attempts=3):
    paramiko = load_paramiko()
    last_exc = None
    for attempt in range(1, attempts + 1):
        for use_key in (False, True):
            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            try:
                if use_key:
                    client.connect(host, username=user, look_for_keys=True, allow_agent=True, timeout=10, banner_timeout=15, auth_timeout=25)
                else:
                    client.connect(host, username=user, password=password, look_for_keys=False, allow_agent=False, timeout=10, banner_timeout=15, auth_timeout=40)
                tr = client.get_transport()
                if tr is not None:
                    tr.set_keepalive(15)
                return client
            except Exception as exc:
                client.close()
                last_exc = exc
                if not isinstance(exc, paramiko.AuthenticationException):
                    break
        if attempt < attempts:
            time.sleep(min(6, 2 * attempt))
    raise last_exc


INSPECT_CTRL_PY = r"""
import json, pathlib, re, subprocess, sys

hdir = pathlib.Path(sys.argv[1])

def clean(lines, n=25):
    return [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:180] for l in lines if l.strip()][-n:]

def pick(lines, pat, n=20):
    rx = re.compile(pat, re.I)
    return [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:180] for l in lines if rx.search(l)][-n:]

out = {'exists': hdir.is_dir()}
if hdir.is_dir():
    entries = []
    for p in sorted(hdir.rglob('*')):
        rel = str(p.relative_to(hdir))
        if len(entries) < 80:
            entries.append(rel + ('/' if p.is_dir() else f' ({p.stat().st_size})'))
    out['entries'] = entries

    # Scan all *.log files under handover dir for timeout / 507015 / 137 / killed / error lines
    log_hits = {}
    for lf in sorted(hdir.rglob('*.log')):
        rel = str(lf.relative_to(hdir))
        try:
            lines = lf.read_text(errors='replace').splitlines()
        except Exception:
            continue
        hits = pick(lines, r'timeout|507015|137|killed|oom|error|assert|fail|us\s*\||BS=|exited|prefix=|wait_done=', 12)
        if hits or 'hostssh' in rel or rel.endswith('node00.log') or rel.endswith('node02.log'):
            log_hits[rel] = {
                'lines': len(lines),
                'hits': hits[-10:],
                'tail': clean(lines, 6),
            }
            if len(log_hits) >= 12:
                break
    out['log_hits'] = log_hits

# Check host memory, disk, and recent OOM kills in dmesg
for key, cmd in (
    ('mem_disk', "free -h | sed -n '1,2p'; df -h / /var/tmp /tmp 2>/dev/null | head -n 6"),
    ('dmesg_oom', "dmesg -T 2>/dev/null | grep -iE 'oom|killed process|out of memory' | tail -n 8 || true"),
    ('host_ssh_peers', "for h in 141.61.92.179 141.61.92.187 141.61.92.191 141.61.92.219 141.61.92.223 141.61.92.227 141.61.92.231; do ssh -o BatchMode=yes -o ConnectTimeout=3 $h echo OK >/dev/null 2>&1 && echo $h:OK || echo $h:FAIL; done"),
):
    p = subprocess.run(['bash', '-lc', cmd], capture_output=True, text=True, timeout=20)
    out[key] = clean((p.stdout or '').splitlines(), 10)

print(json.dumps(out, ensure_ascii=False))
"""

CHECK_NODE_PY = r"""
import json, re, subprocess, sys

cname = sys.argv[1]
do_start = sys.argv[2] == '1'

busy = []
for dev in range(8):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)], capture_output=True, text=True, timeout=8)
    if p.returncode != 0 or 'No process in device.' not in p.stdout or re.search(r'Process id\s*:', p.stdout, re.I):
        busy.append(dev)

di = subprocess.run(['docker', 'inspect', '-f', '{{.State.Status}}|{{.Config.Image}}', cname], capture_output=True, text=True, timeout=10)
c_state = di.stdout.strip() if di.returncode == 0 else 'missing'
if do_start and c_state.startswith(('exited', 'created')):
    subprocess.run(['docker', 'start', cname], capture_output=True, text=True, timeout=20)
    di2 = subprocess.run(['docker', 'inspect', '-f', '{{.State.Status}}|{{.Config.Image}}', cname], capture_output=True, text=True, timeout=10)
    c_state = di2.stdout.strip() if di2.returncode == 0 else c_state

# Also check mounts of deepep_test (e.g. /var/tmp or /deepep-test)
mi = subprocess.run(['docker', 'inspect', '-f', '{{range .Mounts}}{{.Source}}->{{.Destination}} {{end}}', cname], capture_output=True, text=True, timeout=10)
mounts = (mi.stdout or '').strip()[:240] if mi.returncode == 0 else ''
print(json.dumps({'busy': busy, 'container': c_state, 'mounts': mounts}))
"""


def check_one_node(idx, hosts, user, password, do_start):
    time.sleep(0.1 * (idx % 4))
    with ssh_connect_host(hosts[idx], user, password, attempts=3) as c:
        cmd = shlex.join(["python3", "-c", CHECK_NODE_PY, CONTAINER_NAME, "1" if do_start else "0"])
        stdin, out, err = c.exec_command(cmd, timeout=35)
        stdin.close()
        raw = out.read(2048).decode("utf-8", "replace").strip()
        rc = out.channel.recv_exit_status()
        return hosts[idx], (json.loads(raw) if rc == 0 and raw else {"err_rc": rc})


READ_V43_FAIL_PY = r"""
import json, pathlib, re, sys

def clean(lines, n=30):
    return [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:180] for l in lines if l.strip()][-n:]

def pick(lines, pat, n=25):
    rx = re.compile(pat, re.I)
    return [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:180] for l in lines if rx.search(l)][:n]

out = {}
# 1. Inspect /home/ep64-megamoe-c01b11/results for recent V4.3 logs
rdir = pathlib.Path('/home/ep64-megamoe-c01b11/results')
if rdir.is_dir():
    recent = sorted(rdir.rglob('*.log'), key=lambda p: p.stat().st_mtime, reverse=True)
    out['recent_logs'] = [str(p.relative_to(rdir)) + f' ({p.stat().st_size})' for p in recent[:30]]
    v43_hits = {}
    for p in recent[:40]:
        rel = str(p.relative_to(rdir))
        try:
            txt = p.read_text(errors='replace').splitlines()
        except Exception:
            continue
        hits = pick(txt, r'peer wait timeout|local wait timeout|507015|prefix=|wait_done=|40b091d|assert|trap|error|runtimeerror', 20)
        if hits:
            v43_hits[rel] = {'lines': len(txt), 'hits': hits}
            if len(v43_hits) >= 8:
                break
    out['v43_hits'] = v43_hits

# 2. Check /home/ep64-megamoe-c01b11/workspace and /home/ep64-megamoe-c01b11/jit
for name, d in (('workspace', '/home/ep64-megamoe-c01b11/workspace'), ('jit', '/home/ep64-megamoe-c01b11/jit')):
    dp = pathlib.Path(d)
    if dp.is_dir():
        out[name] = sorted(x.name for x in dp.iterdir())[:30]

# 3. Read base-timer0-hostssh4.py (launcher reference)
lp = pathlib.Path('/var/tmp/megamoe_v43_bundle_d6ecda16/base-timer0-hostssh4.py')
if lp.is_file():
    out['hostssh4_py'] = lp.read_text(errors='replace')[:7500]

print(json.dumps(out, ensure_ascii=False))
"""


STAGE_HOST_PY = r"""
import json, pathlib, shlex, shutil, subprocess, sys

hdir = pathlib.Path(sys.argv[1])
bundle_name = sys.argv[2]
revisions = json.loads(sys.argv[3])

def run(cmd, cwd=None, timeout=120):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f'cmd_failed:{cmd[:4]}:{p.returncode}:{(p.stderr or p.stdout)[-300:]}')
    return p.stdout

# 1. Read deepep_test mounts + entrypoint + hostssh4.py tail
di = subprocess.run(['docker', 'inspect', 'deepep_test'], capture_output=True, text=True, timeout=15)
mounts = {}
entry = None
if di.returncode == 0:
    info = json.loads(di.stdout)[0]
    for m in info.get('Mounts') or []:
        mounts[m.get('Destination', '')] = m.get('Source', '')
    entry = {'Entrypoint': info.get('Config', {}).get('Entrypoint'), 'Cmd': info.get('Config', {}).get('Cmd')}

lp = hdir / 'base-timer0-hostssh4.py'
hostssh4_tail = lp.read_text(errors='replace')[6500:] if lp.is_file() else ''

# 2. Pick persistent host path mapped into container (/workspace if bind-mounted)
ws_host = mounts.get('/workspace')
if ws_host and pathlib.Path(ws_host).is_dir():
    stage_host = pathlib.Path(ws_host) / 'megamoe_sentinel_v43_fix'
    stage_ctr = '/workspace/megamoe_sentinel_v43_fix'
else:
    stage_host = hdir / 'staged_src'
    stage_ctr = None
stage_host.mkdir(parents=True, exist_ok=True)

# 3. Copy bundles & extract elfutils headers into persistent host dir (mounted in container if /workspace is bind-mounted)
bundle_path = hdir / bundle_name
copied = {}
for bname in (bundle_name, 'deep-jit.bundle', 'magic_enum.bundle'):
    src_b = hdir / bname
    if src_b.is_file():
        dst_b = stage_host / bname
        if not dst_b.is_file() or dst_b.stat().st_size != src_b.stat().st_size:
            shutil.copy2(src_b, dst_b)
        copied[bname] = dst_b.stat().st_size

inc_dir = stage_host / 'elfutils-inc'
inc_dir.mkdir(parents=True, exist_ok=True)
hdr_tar = hdir / 'base-timer0-hostssh4-headers.tar'
if hdr_tar.is_file() and not (inc_dir / 'usr/include/elfutils/libdwfl.h').is_file():
    run(['tar', '-xf', str(hdr_tar), '-C', str(inc_dir)])

# 4. Unpack git worktrees if host has git (otherwise container will unpack from staged bundles in <5s)
git_bin = shutil.which('git') or next((p for p in ('/usr/bin/git', '/usr/local/bin/git', '/home/miniconda3/bin/git') if pathlib.Path(p).is_file()), None)
checked = {}
if git_bin:
    repo = stage_host / 'repo'
    if not (repo / '.git').is_dir():
        run([git_bin, 'clone', '--no-checkout', str(bundle_path), str(repo)])
    else:
        run([git_bin, 'fetch', str(bundle_path), '+refs/heads/*:refs/heads/*'], cwd=str(repo))
    for name, rev in revisions.items():
        wt = stage_host / name
        if not (wt / '.git').exists():
            run([git_bin, 'worktree', 'add', '--detach', str(wt), rev], cwd=str(repo))
        else:
            run([git_bin, 'checkout', '--detach', '-f', rev], cwd=str(wt))
        checked[name] = run([git_bin, 'rev-parse', 'HEAD'], cwd=str(wt)).strip()
        for sub, bname in (('third-party/deep-jit', 'deep-jit.bundle'), ('third-party/magic_enum', 'magic_enum.bundle')):
            sdir = wt / sub
            if not (sdir / '.git').exists():
                if sdir.exists():
                    run(['rm', '-rf', str(sdir)])
                sdir.parent.mkdir(parents=True, exist_ok=True)
                run([git_bin, 'clone', str(hdir / bname), str(sdir)])

print(json.dumps({
    'status': 'PASS',
    'npu_work_started': False,
    'git_bin': git_bin,
    'stage_host': str(stage_host),
    'stage_ctr': stage_ctr,
    'copied_bundles': copied,
    'checked': checked,
    'elfutils_ok': (inc_dir / 'usr/include/elfutils/libdwfl.h').is_file(),
    'workspace_mount': ws_host,
    'results_mount': mounts.get('/deepep-test/megamoe-ep64-results'),
    'jit_mount': mounts.get('/deepep-test/jit'),
    'entry': entry,
    'hostssh4_tail': hostssh4_tail,
}, ensure_ascii=False))
"""


def run_local(cmd, cwd=None, timeout=180):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"local_cmd_failed:{cmd[:4]}:{p.returncode}:{(p.stderr or p.stdout)[-200:]}")
    return p.stdout


def build_and_upload_main_bundle(client, repo_url, upstream_url, revisions, remote_bundle_name, upload_dir=HANDOVER_DIR):
    cache = Path(tempfile.gettempdir()) / "megamoe-ep64-deepgemm-src"
    if not (cache / ".git").is_dir():
        run_local(["git", "clone", repo_url, str(cache)], timeout=240)
    else:
        run_local(["git", "remote", "set-url", "origin", repo_url], cwd=str(cache), timeout=30)
    remotes = run_local(["git", "remote"], cwd=str(cache), timeout=30).splitlines()
    if "upstream" not in remotes:
        run_local(["git", "remote", "add", "upstream", upstream_url], cwd=str(cache), timeout=30)
    run_local(["git", "fetch", "origin", "--prune"], cwd=str(cache), timeout=180)
    run_local(["git", "fetch", "upstream", "develop/main"], cwd=str(cache), timeout=180)
    for branch, rev in revisions.items():
        run_local(["git", "branch", "-f", branch, rev], cwd=str(cache), timeout=30)
        actual = run_local(["git", "rev-parse", branch], cwd=str(cache), timeout=30).strip()
        if actual != rev:
            raise RuntimeError(f"GREEN_SHA_MISMATCH:{branch}:{actual}!={rev}")
    bdir = Path(tempfile.gettempdir()) / "megamoe-ep64-bundles"
    bdir.mkdir(parents=True, exist_ok=True)
    bpath = bdir / remote_bundle_name
    run_local(["git", "bundle", "create", str(bpath), *revisions.keys()], cwd=str(cache), timeout=120)
    stdin, out, err = client.exec_command(shlex.join(["mkdir", "-p", upload_dir]), timeout=15)
    stdin.close()
    out.channel.recv_exit_status()
    sftp = client.open_sftp()
    try:
        sftp.put(str(bpath), f"{upload_dir}/{remote_bundle_name}")
    finally:
        sftp.close()
    return bpath.stat().st_size


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    action = options.get("action", "inspect")
    do_start = bool(options.get("start_containers", False))

    logging.disable(logging.CRITICAL)
    pod_hosts, user, password = load_pod_credentials()
    hosts = options.get("hosts", pod_hosts)

    if action == "stage_bundle":
        repo_url = options.get("repo_url", "https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git")
        upstream_url = options.get("upstream_url", "https://github.com/baimangmang3/DeepGEMM-Ascend-public.git")
        revisions = options["revisions"]
        bundle_name = options.get("bundle_name", "main-6a723ff.bundle")
        upload_dir = options.get("upload_dir", HANDOVER_DIR)
        with ssh_connect_host(hosts[0], user, password, attempts=3) as ctrl:
            bsize = 0 if options.get("skip_upload") else build_and_upload_main_bundle(ctrl, repo_url, upstream_url, revisions, bundle_name, upload_dir=upload_dir)
            if options.get("upload_only"):
                print(json.dumps({"status": "PASS", "npu_work_started": False, "upload_dir": upload_dir, "bundle_name": bundle_name, "bundle_bytes": bsize, "revisions": revisions}, ensure_ascii=False))
                return 0
            cmd = shlex.join(["python3", "-c", STAGE_HOST_PY, HANDOVER_DIR, bundle_name, json.dumps(revisions)])
            stdin, out, err = ctrl.exec_command(cmd, timeout=180)
            stdin.close()
            raw = out.read(32000).decode("utf-8", "replace").strip()
            rc = out.channel.recv_exit_status()
            if rc != 0:
                et = err.read(2048).decode("utf-8", "replace").strip()
                print(json.dumps({"status": "FAIL", "rc": rc, "out": raw[-500:], "err": et[-500:]}, ensure_ascii=False))
                return 0
            res = json.loads(raw)
            res["bundle_bytes"] = bsize
            print(re.sub(r"[<>|&$`]", " ", json.dumps(res, ensure_ascii=False))[:24000])
        return 0

    if action == "read_v43_fail":
        with ssh_connect_host(hosts[0], user, password, attempts=3) as ctrl:
            cmd = shlex.join(["python3", "-c", READ_V43_FAIL_PY])
            stdin, out, err = ctrl.exec_command(cmd, timeout=30)
            stdin.close()
            raw = out.read(32000).decode("utf-8", "replace").strip()
            print(re.sub(r"[<>|&$`]", " ", raw)[:24000])
        return 0

    if action == "inspect":
        with ssh_connect_host(hosts[0], user, password, attempts=3) as ctrl:
            cmd = shlex.join(["python3", "-c", INSPECT_CTRL_PY, HANDOVER_DIR])
            stdin, out, err = ctrl.exec_command(cmd, timeout=45)
            stdin.close()
            ctrl_raw = out.read(32000).decode("utf-8", "replace").strip()
            ctrl_info = json.loads(ctrl_raw) if ctrl_raw else {"empty": True}

        with ThreadPoolExecutor(max_workers=4) as pool:
            nodes = dict(pool.map(lambda i: check_one_node(i, hosts, user, password, do_start), range(len(hosts))))

        res = {"status": "PASS", "npu_work_started": False, "ctrl": ctrl_info, "nodes": nodes}
        payload = re.sub(r"[<>|&$`]", " ", json.dumps(res, ensure_ascii=False))
        print(payload[:24000])
        return 0

    raise ValueError(f"unsupported_action:{action}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "err": type(exc).__name__, "msg": re.sub(r"[<>|&$`'\"]", " ", str(exc))[:300]}))
        raise SystemExit(0)
