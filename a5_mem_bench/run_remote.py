#!/usr/bin/env python3
"""Upload benchmark sources to ModelArts SFS Turbo, pick an idle 8-card A5 worker, build and run."""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

KEY_NAME = "public_huabei3_fp8"
ENTRY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = 31586
REMOTE_REPO = "/mnt/sfsturbo/tilexr/workspaces/c00996840/repos/a5_h2d_d2h_mte_mem"
REMOTE_RUN = "/mnt/sfsturbo/tilexr/workspaces/c00996840/runs/20261224_a5_h2d_d2h_mte_mem"
LOCAL_BUILD = "/tmp/tilexr/c00996840/a5_mem_bench/build"

CAND_WORKERS = [
    ("worker-4", "10.129.104.48", 30010),
    ("worker-5", "10.129.107.113", 30011),
    ("worker-6", "10.129.107.81", 30013),
    ("worker-7", "10.129.110.216", 30014),
    ("worker-12", "10.129.111.95", 30004),
    ("worker-13", "10.129.107.164", 30005),
    ("worker-14", "10.129.107.34", 30006),
    ("worker-15", "10.129.104.41", 30007),
    ("worker-2", "10.129.109.119", 30008),
    ("worker-3", "10.129.111.34", 30009),
    ("worker-8", "10.129.110.35", 30015),
    ("worker-9", "10.129.111.111", 30017),
    ("worker-10", "10.129.108.192", 30002),
    ("worker-11", "10.129.111.151", 30003),
    ("worker-0", "10.129.111.86", 30000),
    ("worker-1", "10.129.111.26", 30001),
]


def find_key():
    d = Path.home() / ".ssh"
    lo = KEY_NAME.lower()
    for p in sorted(d.iterdir()):
        if p.is_file() and lo in p.name.lower() and not p.name.lower().endswith(".pub"):
            return p
    raise RuntimeError(f"Key {KEY_NAME} not found in {d}")


def find_ssh():
    s = shutil.which("ssh")
    if s:
        return s
    for pref in ("C:/Windows/System32/OpenSSH", "C:/Program Files/Git/usr/bin"):
        c = Path(pref) / "ssh.exe"
        if c.is_file():
            return str(c)
    raise RuntimeError("ssh binary not found")


def ssh_base(ssh_bin, kf):
    return [
        ssh_bin,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=30",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-i", str(kf),
        "-p", str(ENTRY_PORT),
        f"root@{ENTRY_HOST}",
    ]


def upload_sources(ssh_bin, kf, src_dir: Path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for f in sorted(src_dir.iterdir()):
            if f.is_file() and f.suffix in {".cpp", ".h", ".py", ".sh"}:
                tf.add(str(f), arcname=f.name)
    data = buf.getvalue()
    cmd = (
        f"env -u BASH_ENV bash -c '"
        f"set -e; mkdir -p {REMOTE_REPO}/src {REMOTE_REPO}/bin {REMOTE_RUN}; "
        f"tar -xzf - -C {REMOTE_REPO}/src; echo __UPLOAD_OK__'"
    )
    p = subprocess.run([*ssh_base(ssh_bin, kf), cmd], input=data, capture_output=True, timeout=60)
    if p.returncode != 0 or b"__UPLOAD_OK__" not in p.stdout:
        raise RuntimeError(f"Upload failed rc={p.returncode}: {p.stderr.decode('utf-8', 'replace')[-400:]}")


def run_remote_action(ssh_bin, kf, action: str, extra_args: str, preferred_worker: str, timeout: int):
    remote_py = f"""import concurrent.futures, json, os, re, shlex, subprocess, sys
env = dict(os.environ); env.pop('BASH_ENV', None); env.pop('ENV', None)
cands = {CAND_WORKERS!r}
pref = {preferred_worker!r}
if pref:
    cands = sorted(cands, key=lambda x: 0 if x[0] == pref else 1)

def ssh_w(ip, pt, cmd, t=120):
    return subprocess.run(
        ['ssh', '-n', '-p', str(pt), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=6',
         '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=30',
         '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
         f'root@{{ip}}', cmd],
        capture_output=True, text=True, timeout=t, env=env
    )

def is_idle(w):
    nm, ip, pt = w
    try:
        p = ssh_w(ip, pt, 'env -u BASH_ENV npu-smi info', 15)
    except subprocess.TimeoutExpired:
        return (False, w, [], 0)
    txt = p.stdout
    utils = [int(m.group(1)) for m in re.finditer(r'\\|\\s*NA\\s*\\|\\s*(\\d+)\\s+\\d+\\s*/\\s*\\d+\\s+(\\d+)\\s*/\\s*(\\d+)', txt)]
    none_cnt = txt.count('No running processes')
    return (p.returncode == 0 and len(utils) == 8 and max(utils) == 0 and none_cnt == 8, w, utils, none_cnt)

chosen = None
checked = []
import time as _sel_time
for _attempt in range(12):
    checked = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as _ex:
        _results = list(_ex.map(is_idle, cands))
    for ok, w, utils, nc in _results:
        checked.append({{'name': w[0], 'ok': ok, 'max_u': max(utils) if utils else -1, 'none_cnt': nc}})
        if ok and chosen is None:
            chosen = w
    if chosen is not None:
        break
    print('__WAIT_IDLE__', flush=True)
    _sel_time.sleep(15)

if not chosen:
    print('__ERR__' + json.dumps({{'error': 'No 8-card idle worker available', 'checked': checked}}))
    sys.exit(2)

nm, ip, pt = chosen
action = {action!r}
extra = {extra_args!r}

build_sh = r'''set -e
export BASH_ENV=
source /usr/local/Ascend/ascend-toolkit/set_env.sh
ARCH=$(uname -m)
ASCEND_HOME="${{ASCEND_HOME_PATH:-/usr/local/Ascend/cann-9.2.2}}"
DRIVER_LIB="/usr/local/Ascend/driver/lib64/driver"
SRC="{REMOTE_REPO}/src"
BIN="{REMOTE_REPO}/bin"
BLD="{LOCAL_BUILD}"
mkdir -p "$BLD" "$BIN" "{REMOTE_RUN}"

# Build Ascend C kernel .so only if source changed or missing
if [ ! -f "$BLD/liba5_mte_kernel.so" ] || [ "$SRC/a5_mte_kernel.cpp" -nt "$BLD/liba5_mte_kernel.so" ]; then
  bisheng -xasc -Xhost-start -ftrapv -Xhost-end \
    --npu-arch=dav-3510 --cce-auto-infer-kernel-type=false \
    -std=gnu++17 -O2 -fPIC -shared --cce-fatobj-link \
    -I"$ASCEND_HOME/compiler/tikcpp" \
    -I"$ASCEND_HOME/compiler/tikcpp/tikcfw" \
    -I"$ASCEND_HOME/compiler/tikcpp/tikcfw/impl" \
    -I"$ASCEND_HOME/compiler/tikcpp/tikcfw/interface" \
    -I"$ASCEND_HOME/${{ARCH}}-linux/tikcpp" \
    -I"$ASCEND_HOME/${{ARCH}}-linux/tikcpp/tikcfw" \
    -I"$ASCEND_HOME/${{ARCH}}-linux/tikcpp/tikcfw/impl" \
    -I"$ASCEND_HOME/${{ARCH}}-linux/tikcpp/tikcfw/interface" \
    -I"$ASCEND_HOME/${{ARCH}}-linux/pkg_inc" \
    -I"$ASCEND_HOME/${{ARCH}}-linux/pkg_inc/runtime" \
    -I"$ASCEND_HOME/${{ARCH}}-linux/include" \
    "$SRC/a5_mte_kernel.cpp" \
    -L"$DRIVER_LIB" -L"$ASCEND_HOME/${{ARCH}}-linux/lib64" -L"$ASCEND_HOME/${{ARCH}}-linux/devlib" \
    -lruntime -lascendcl -lstdc++ -lm -ltiling_api -lplatform -lc_sec -ldl -lpthread \
    -o "$BLD/liba5_mte_kernel.so.tmp"
  mv -f "$BLD/liba5_mte_kernel.so.tmp" "$BLD/liba5_mte_kernel.so"
fi

# Clean LD_LIBRARY_PATH: NEVER include devlib at runtime!
CLEAN_LD=$(echo ":$LD_LIBRARY_PATH:" | tr ':' '\\n' | grep -v '/devlib' | grep -v '^$' | paste -sd ':' -)
export LD_LIBRARY_PATH="$DRIVER_LIB:$ASCEND_HOME/${{ARCH}}-linux/lib64:$BLD:$CLEAN_LD"

if [ "$TARGET_ACTION" = "p0" ]; then
  g++ -std=gnu++17 -O3 -I"$SRC" -I"$ASCEND_HOME/include" -I"$ASCEND_HOME/${{ARCH}}-linux/include" \
    "$SRC/p0_probe.cpp" "$BLD/liba5_mte_kernel.so" \
    -L"$DRIVER_LIB" -L"$ASCEND_HOME/${{ARCH}}-linux/lib64" \
    -Wl,-rpath,"$BLD:$DRIVER_LIB:$ASCEND_HOME/${{ARCH}}-linux/lib64" \
    -lascendcl -lruntime -lnuma -ldl -lpthread -o "$BLD/p0_probe"
  "$BLD/p0_probe" $EXTRA_ARGS
elif [ "$TARGET_ACTION" = "bench" ] || [ "$TARGET_ACTION" = "p3" ] || [ "$TARGET_ACTION" = "suites" ]; then
  if [ ! -f "$BLD/a5_mem_bench" ] || [ "$SRC/a5_mem_bench.cpp" -nt "$BLD/a5_mem_bench" ] || [ "$BLD/liba5_mte_kernel.so" -nt "$BLD/a5_mem_bench" ]; then
    g++ -std=gnu++17 -O3 -march=armv8.2-a -I"$SRC" -I"$ASCEND_HOME/include" -I"$ASCEND_HOME/${{ARCH}}-linux/include" \
      "$SRC/a5_mem_bench.cpp" "$BLD/liba5_mte_kernel.so" \
      -L"$DRIVER_LIB" -L"$ASCEND_HOME/${{ARCH}}-linux/lib64" \
      -Wl,-rpath,"$BLD:$DRIVER_LIB:$ASCEND_HOME/${{ARCH}}-linux/lib64" \
      -lascendcl -lruntime -lnuma -ldl -lpthread -o "$BLD/a5_mem_bench.tmp"
    mv -f "$BLD/a5_mem_bench.tmp" "$BLD/a5_mem_bench"
  fi
  if [ "$TARGET_ACTION" = "bench" ]; then
    "$BLD/a5_mem_bench" $EXTRA_ARGS
  elif [ "$TARGET_ACTION" = "p3" ]; then
    python3 "$SRC/run_p3_multi.py" "$BLD/a5_mem_bench" $EXTRA_ARGS
  else
    for S in $EXTRA_ARGS; do
      echo "===== RUNNING SUITE: $S ====="
      if [ "$S" = "p3" ]; then
        python3 "$SRC/run_p3_multi.py" "$BLD/a5_mem_bench" "{REMOTE_RUN}/p3_multicard.csv"
      else
        "$BLD/a5_mem_bench" --suite "$S" --dev 0 --out "{REMOTE_RUN}/${{S}}.csv"
      fi
    done
  fi
elif [ "$TARGET_ACTION" = "cleanup" ]; then
  rm -rf /tmp/tilexr/c00996840/a5_mem_bench
  echo "CLEANUP_OK"
fi
'''

# Write build_sh to per-worker path on shared repo to avoid any parallel write conflict
sh_path = f'{REMOTE_REPO}/src/_run_action_{{nm}}.sh'
with open(sh_path, 'w', encoding='utf-8') as f:
    f.write(build_sh)
os.chmod(sh_path, 0o755)

run_cmd = f"env -u BASH_ENV TARGET_ACTION={{shlex.quote(action)}} EXTRA_ARGS={{shlex.quote(extra)}} bash {{shlex.quote(sh_path)}}"
# Run with periodic keepalive heartbeat to prevent ModelArts gateway idle reset
p_run = subprocess.Popen(
    ['ssh', '-n', '-p', str(pt), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=6',
     '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=30',
     '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
     f'root@{{ip}}', run_cmd],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env
)
import time as _time
_deadline = _time.monotonic() + {max(60, timeout - 30)}
_out_chunks = []
_err_chunks = []
while True:
    try:
        so, se = p_run.communicate(timeout=15)
        _out_chunks.append(so)
        _err_chunks.append(se)
        break
    except subprocess.TimeoutExpired:
        print('__HB__', flush=True)
        if _time.monotonic() >= _deadline:
            p_run.kill()
            so, se = p_run.communicate()
            _out_chunks.append(so)
            _err_chunks.append(se + '\\nTIMED_OUT')
            break
_stdout_all = ''.join(_out_chunks)
_stderr_all = ''.join(_err_chunks)
post_ok, _, post_utils, post_nc = is_idle(chosen)
print('__DONE__' + json.dumps({{
    'worker': nm, 'ip': ip, 'port': pt,
    'rc': p_run.returncode,
    'post_idle_ok': post_ok, 'post_none_cnt': post_nc,
    'stdout': _stdout_all[-50000:],
    'stderr': _stderr_all[-4000:],
}}, ensure_ascii=False))
"""
    p = subprocess.run(
        [*ssh_base(ssh_bin, kf), "python3 -"],
        input=remote_py,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    lines = [l for l in p.stdout.splitlines() if l.startswith(("__DONE__", "__ERR__"))]
    if not lines:
        sys.stderr.write(f"Remote exec failed rc={p.returncode}: stdout={p.stdout[-800:]} stderr={p.stderr[-800:]}\n")
        sys.exit(1)
    tag_line = lines[-1]
    if tag_line.startswith("__ERR__"):
        sys.stderr.write(tag_line[7:] + "\n")
        sys.exit(2)
    res = json.loads(tag_line[8:])
    print(json.dumps({
        "worker": res["worker"],
        "rc": res["rc"],
        "post_idle_ok": res["post_idle_ok"],
        "post_none_cnt": res["post_none_cnt"],
    }, ensure_ascii=False))
    if res["stdout"]:
        print(res["stdout"])
    if res["rc"] != 0:
        sys.stderr.write(res["stderr"][-2500:] + "\n")
        sys.exit(res["rc"])


def run_parallel_suites(ssh_bin, kf, suites: list, timeout: int):
    remote_py = f"""import concurrent.futures, json, os, re, shlex, subprocess, sys, time
env = dict(os.environ); env.pop('BASH_ENV', None); env.pop('ENV', None)
cands = {CAND_WORKERS!r}
suites = {suites!r}

def ssh_w(ip, pt, cmd, t=120):
    return subprocess.run(
        ['ssh', '-n', '-p', str(pt), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=6',
         '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=30',
         '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
         f'root@{{ip}}', cmd],
        capture_output=True, text=True, timeout=t, env=env
    )

def is_idle(w):
    nm, ip, pt = w
    try:
        p = ssh_w(ip, pt, 'env -u BASH_ENV npu-smi info', 15)
    except Exception:
        return (False, w, [], 0)
    txt = p.stdout
    utils = [int(m.group(1)) for m in re.finditer(r'\\|\\s*NA\\s*\\|\\s*(\\d+)\\s+\\d+\\s*/\\s*\\d+\\s+(\\d+)\\s*/\\s*(\\d+)', txt)]
    none_cnt = txt.count('No running processes')
    return (p.returncode == 0 and len(utils) == 8 and max(utils) == 0 and none_cnt == 8, w, utils, none_cnt)

with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    res_idle = list(ex.map(is_idle, cands))
idle_ws = [w for ok, w, _, _ in res_idle if ok]
if len(idle_ws) < len(suites):
    print('__ERR__' + json.dumps({{'error': f'Need {{len(suites)}} idle workers, found {{len(idle_ws)}}', 'idle': [w[0] for w in idle_ws]}}))
    sys.exit(2)

assign = list(zip(suites, idle_ws[:len(suites)]))
print('__ASSIGN__' + json.dumps({{s: w[0] for s, w in assign}}), flush=True)

build_sh = r'''set -e
export BASH_ENV=
source /usr/local/Ascend/ascend-toolkit/set_env.sh
ARCH=$(uname -m)
ASCEND_HOME="${{ASCEND_HOME_PATH:-/usr/local/Ascend/cann-9.2.2}}"
DRIVER_LIB="/usr/local/Ascend/driver/lib64/driver"
SRC="{REMOTE_REPO}/src"
BLD="{LOCAL_BUILD}"
mkdir -p "$BLD" "{REMOTE_RUN}"

if [ ! -f "$BLD/liba5_mte_kernel.so" ] || [ "$SRC/a5_mte_kernel.cpp" -nt "$BLD/liba5_mte_kernel.so" ]; then
  bisheng -xasc -Xhost-start -ftrapv -Xhost-end \
    --npu-arch=dav-3510 --cce-auto-infer-kernel-type=false \
    -std=gnu++17 -O2 -fPIC -shared --cce-fatobj-link \
    -I"$ASCEND_HOME/compiler/tikcpp" \
    -I"$ASCEND_HOME/compiler/tikcpp/tikcfw" \
    -I"$ASCEND_HOME/compiler/tikcpp/tikcfw/impl" \
    -I"$ASCEND_HOME/compiler/tikcpp/tikcfw/interface" \
    -I"$ASCEND_HOME/${{ARCH}}-linux/tikcpp" \
    -I"$ASCEND_HOME/${{ARCH}}-linux/tikcpp/tikcfw" \
    -I"$ASCEND_HOME/${{ARCH}}-linux/tikcpp/tikcfw/impl" \
    -I"$ASCEND_HOME/${{ARCH}}-linux/tikcpp/tikcfw/interface" \
    -I"$ASCEND_HOME/${{ARCH}}-linux/pkg_inc" \
    -I"$ASCEND_HOME/${{ARCH}}-linux/pkg_inc/runtime" \
    -I"$ASCEND_HOME/${{ARCH}}-linux/include" \
    "$SRC/a5_mte_kernel.cpp" \
    -L"$DRIVER_LIB" -L"$ASCEND_HOME/${{ARCH}}-linux/lib64" -L"$ASCEND_HOME/${{ARCH}}-linux/devlib" \
    -lruntime -lascendcl -lstdc++ -lm -ltiling_api -lplatform -lc_sec -ldl -lpthread \
    -o "$BLD/liba5_mte_kernel.so.tmp"
  mv -f "$BLD/liba5_mte_kernel.so.tmp" "$BLD/liba5_mte_kernel.so"
fi

CLEAN_LD=$(echo ":$LD_LIBRARY_PATH:" | tr ':' '\\n' | grep -v '/devlib' | grep -v '^$' | paste -sd ':' -)
export LD_LIBRARY_PATH="$DRIVER_LIB:$ASCEND_HOME/${{ARCH}}-linux/lib64:$BLD:$CLEAN_LD"

if [ ! -f "$BLD/a5_mem_bench" ] || [ "$SRC/a5_mem_bench.cpp" -nt "$BLD/a5_mem_bench" ] || [ "$BLD/liba5_mte_kernel.so" -nt "$BLD/a5_mem_bench" ]; then
  g++ -std=gnu++17 -O3 -march=armv8.2-a -I"$SRC" -I"$ASCEND_HOME/include" -I"$ASCEND_HOME/${{ARCH}}-linux/include" \
    "$SRC/a5_mem_bench.cpp" "$BLD/liba5_mte_kernel.so" \
    -L"$DRIVER_LIB" -L"$ASCEND_HOME/${{ARCH}}-linux/lib64" \
    -Wl,-rpath,"$BLD:$DRIVER_LIB:$ASCEND_HOME/${{ARCH}}-linux/lib64" \
    -lascendcl -lruntime -lnuma -ldl -lpthread -o "$BLD/a5_mem_bench.tmp"
  mv -f "$BLD/a5_mem_bench.tmp" "$BLD/a5_mem_bench"
fi

"$BLD/a5_mem_bench" --suite "$TARGET_SUITE" --dev 0 --out "{REMOTE_RUN}/${{TARGET_SUITE}}.csv"
'''

procs = []
for s, w in assign:
    nm, ip, pt = w
    sh_path = f'{REMOTE_REPO}/src/_run_par_{{nm}}.sh'
    with open(sh_path, 'w', encoding='utf-8') as f:
        f.write(build_sh)
    os.chmod(sh_path, 0o755)
    cmd = f"env -u BASH_ENV TARGET_SUITE={{shlex.quote(s)}} bash {{shlex.quote(sh_path)}}"
    p = subprocess.Popen(
        ['ssh', '-n', '-p', str(pt), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=6',
         '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=30',
         '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
         f'root@{{ip}}', cmd],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env
    )
    procs.append((s, w, p))

deadline = time.monotonic() + {max(60, timeout - 35)}
results = {{}}
while len(results) < len(procs):
    all_done = True
    for s, w, p in procs:
        if s in results:
            continue
        rc = p.poll()
        if rc is not None:
            so, se = p.communicate()
            ok_post, _, _, nc_post = is_idle(w)
            results[s] = {{
                'worker': w[0], 'rc': rc, 'post_idle_ok': ok_post, 'post_none_cnt': nc_post,
                'stdout_tail': so[-1500:], 'stderr_tail': se[-800:]
            }}
        else:
            all_done = False
    if all_done:
        break
    if time.monotonic() >= deadline:
        for s, w, p in procs:
            if s not in results:
                p.kill()
                so, se = p.communicate()
                results[s] = {{'worker': w[0], 'rc': -9, 'timeout': True, 'stdout_tail': so[-800:], 'stderr_tail': se[-400:]}}
        break
    print('__HB__', flush=True)
    time.sleep(15)

print('__DONE__' + json.dumps(results, ensure_ascii=False))
"""
    p = subprocess.run(
        [*ssh_base(ssh_bin, kf), "python3 -"],
        input=remote_py,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    lines = [l for l in p.stdout.splitlines() if l.startswith(("__DONE__", "__ERR__"))]
    if not lines:
        sys.stderr.write(f"Parallel exec failed rc={p.returncode}: stdout={p.stdout[-800:]} stderr={p.stderr[-800:]}\n")
        sys.exit(1)
    tag = lines[-1]
    if tag.startswith("__ERR__"):
        sys.stderr.write(tag[7:] + "\n")
        sys.exit(2)
    res = json.loads(tag[8:])
    bad = []
    for s, info in res.items():
        print(f"=== {s} ({info['worker']}) rc={info['rc']} post_idle={info.get('post_idle_ok')} ===")
        if info.get("stdout_tail"):
            print(info["stdout_tail"])
        if info["rc"] != 0:
            bad.append(s)
            if info.get("stderr_tail"):
                sys.stderr.write(f"[{s} stderr] " + info["stderr_tail"] + "\n")
    if bad:
        sys.exit(1)


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, help="JSON args file from CrossZoneScript")
    parsed, _ = parser.parse_known_args()
    cfg = {}
    if parsed.args_file and parsed.args_file.is_file():
        cfg = json.loads(parsed.args_file.read_text(encoding="utf-8"))

    action = cfg.get("action", "p0")
    extra_args = cfg.get("extra_args", "0")
    preferred_worker = cfg.get("worker", "")
    timeout = int(cfg.get("timeout", 240))
    skip_upload = bool(cfg.get("skip_upload", False))

    kf = find_key()
    ssh_bin = find_ssh()
    src_dir = Path(__file__).resolve().parent
    if action == "fetch_file":
        remote_path = cfg["path"]
        offset = int(cfg.get("offset", 0))
        limit = int(cfg.get("limit", 50000))
        py_read = (
            f"p={remote_path!r}\n"
            "import os,sys\n"
            "if not os.path.isfile(p): sys.stderr.write('NOT_FOUND\\n'); sys.exit(2)\n"
            f"data=open(p,'rb').read()[{offset}:{offset+limit}]\n"
            "sys.stdout.write('__FILE_BEGIN__\\n')\n"
            "sys.stdout.write(data.decode('utf-8','replace'))\n"
            "sys.stdout.write('\\n__FILE_END__')\n"
        )
        pr = subprocess.run([*ssh_base(ssh_bin, kf), "python3 -"], input=py_read, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        if pr.returncode != 0 or "__FILE_BEGIN__\n" not in pr.stdout:
            sys.stderr.write(f"fetch failed rc={pr.returncode}: {pr.stderr[-400:]}\n")
            sys.exit(1)
        body = pr.stdout.split("__FILE_BEGIN__\n", 1)[1].rsplit("\n__FILE_END__", 1)[0]
        print(body)
        return
    if not skip_upload:
        upload_sources(ssh_bin, kf, src_dir)
    if action == "upload_only":
        print("UPLOAD_ONLY_OK")
        return
    if action == "parallel_suites":
        suites = cfg.get("suites", [])
        run_parallel_suites(ssh_bin, kf, suites, timeout)
        return
    run_remote_action(ssh_bin, kf, action, extra_args, preferred_worker, timeout)


if __name__ == "__main__":
    main()
