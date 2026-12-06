#!/usr/bin/env python3
"""Read-only diagnostic script for previous ep64-prepare failure and controller workspace/cache state."""
import argparse
import json
import logging
from pathlib import Path
import shlex

from ssh_util import load_pod_credentials, ssh_connect

REMOTE_INSPECT_PY = r"""
import json, pathlib, subprocess, sys

container = sys.argv[1]
workdir = sys.argv[2]

inner = r'''
import json, pathlib, subprocess, sys

repo = pathlib.Path(sys.argv[1])
zzy_repo = pathlib.Path('/workspace/zzy/DeepGEMM-Ascend-public')
cache = zzy_repo / '.megamoe-runs' / 'code'

def run_out(argv, cwd=None, timeout=15):
    try:
        p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return {'rc': p.returncode, 'out': (p.stdout or '').strip()[:1000], 'err': (p.stderr or '').strip()[:1000]}
    except Exception as exc:
        return {'rc': -1, 'err': type(exc).__name__}

report = {
    'workdir': str(repo),
    'workdir_exists': repo.exists(),
    'workdir_is_git': (repo / '.git').is_dir(),
    'cache_exists': cache.is_dir(),
    'zzy_repo_exists': zzy_repo.is_dir(),
    'zzy_megamoe_git_exists': (zzy_repo / 'scripts' / 'megamoe_git.sh').is_file(),
    'npu_work_started': False,
}

if (repo / '.git').is_dir():
    report['workdir_head'] = run_out(['git', 'rev-parse', 'HEAD'], cwd=str(repo))
    report['workdir_branch'] = run_out(['git', 'rev-parse', '--abbrev-ref', 'HEAD'], cwd=str(repo))
    report['workdir_remotes'] = run_out(['git', 'remote', '-v'], cwd=str(repo))
    report['workdir_status'] = run_out(['git', 'status', '-sb'], cwd=str(repo))
    report['workdir_submodules'] = {
        dep: (repo / dep / '.git').exists()
        for dep in ('third-party/deep-jit', 'third-party/magic_enum')
    }

if zzy_repo.is_dir():
    report['zzy_submodules'] = {
        dep: (zzy_repo / dep / '.git').exists()
        for dep in ('third-party/deep-jit', 'third-party/magic_enum')
    }

if cache.is_dir():
    entries = sorted(p.name for p in cache.iterdir())
    report['cache_total_entries'] = len(entries)
    report['cache_c69b0da'] = [e for e in entries if e.startswith('c69b0da')]
    report['cache_60b8da5'] = [e for e in entries if e.startswith('60b8da5')]
    report['cache_native'] = [e for e in entries if e.startswith('native-')]
    report['cache_sample_tail'] = entries[-15:]

print(json.dumps(report, ensure_ascii=False))
'''

p = subprocess.run(
    ['docker', 'exec', container, '/usr/bin/python3', '-c', inner, workdir],
    capture_output=True, text=True, timeout=60,
)
if p.returncode != 0:
    print(json.dumps({
        'status': 'FAIL',
        'rc': p.returncode,
        'stderr_tail': (p.stderr or '').splitlines()[-15:],
        'npu_work_started': False,
    }))
    sys.exit(2)
print(p.stdout.strip())
"""


def read_prev_session_prepare_logs(prev_session_id):
    info = {"prev_session_id": prev_session_id, "found": False}
    base = Path.cwd().parent / prev_session_id / "runs" / "ep64-prepare" / "1" / "execution"
    if not base.is_dir():
        info["checked_path_exists"] = False
        return info
    info["found"] = True
    for name in ("stdout.log", "stderr.log", "receipt.json"):
        p = base / name
        if p.is_file():
            text = p.read_text(encoding="utf-8", errors="replace")
            if name == "receipt.json":
                try:
                    data = json.loads(text)
                    info["receipt"] = {
                        k: data.get(k)
                        for k in ("status", "exit_code", "started_at", "finished_at", "duration_seconds")
                        if k in data
                    }
                except Exception:
                    info["receipt_raw_tail"] = text.splitlines()[-10:]
            else:
                lines = text.splitlines()
                info[name] = {
                    "line_count": len(lines),
                    "tail": [ln[:400] for ln in lines[-35:]],
                }
    return info


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    controller = options.get("controller", "141.61.54.180")
    container = options.get("container", "deepep_test")
    workdir = options.get("workdir", "/workspace/dhp-5cfdc149/DeepGEMM-Ascend-public")
    prev_session_id = options.get("prev_session_id", "5cfdc149-8920-4579-89d1-0ead56c283bf")
    assert container == "deepep_test"

    logging.disable(logging.CRITICAL)
    local_logs = read_prev_session_prepare_logs(prev_session_id)

    hosts, user, password = load_pod_credentials()
    ctrl_idx = hosts.index(controller)
    with ssh_connect(ctrl_idx, hosts, user, password) as client:
        cmd = shlex.join(["python3", "-c", REMOTE_INSPECT_PY, container, workdir])
        stdin, out, err = client.exec_command(cmd, timeout=75)
        stdin.close()
        raw = out.read(32768)
        errors = err.read(4096)
        rc = out.channel.recv_exit_status()
        assert rc == 0 and not errors, f"remote_inspect_failed:{rc}"
        remote_info = json.loads(raw.decode("utf-8", "replace"))

    print(json.dumps({
        "status": "PASS",
        "prev_prepare_logs": local_logs,
        "controller_state": remote_info,
        "npu_work_started": False,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error_type": type(exc).__name__, "npu_work_started": False}))
        raise SystemExit(2)
