#!/usr/bin/env python3
"""Generic artifact stager (ProxyCommand scp with stdin fallback), wheel installer, and project inspector."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def _clean(text: object, limit: int = 800) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def _ssh_base(ssh_bin: str, key_path: str, host: str, port: int, user: str) -> list[str]:
    return [
        ssh_bin, "-F", "none", "-T", "-i", key_path, "-p", str(port),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR", f"{user}@{host}",
    ]


def _ssh_py(base: list[str], code: str, marker: str, timeout: int = 90) -> dict:
    try:
        p = subprocess.run(base + ["python3 -B -"], input=code.encode("utf-8"), capture_output=True, timeout=timeout)
    except Exception as exc:
        return {"rc": -1, "err": _clean(exc, 300)}
    so = p.stdout.decode("utf-8", "replace").replace("\r", "")
    se = p.stderr.decode("utf-8", "replace").replace("\r", "")
    b, e = f"BEGIN_{marker}_JSON", f"END_{marker}_JSON"
    if b in so and e in so:
        try:
            return {"rc": p.returncode, "data": json.loads(so.split(b, 1)[1].split(e, 1)[0].strip()), "err": _clean(se, 300)}
        except Exception as exc:
            return {"rc": p.returncode, "err": _clean(f"json_err:{exc}", 300)}
    return {"rc": p.returncode, "err": _clean(se, 400), "tail": _clean(so[-500:], 500)}


def _remote_check(base: list[str], remote_dir: str, name: str, expected_size: int, expected_sha: str) -> dict:
    code = (
        "import hashlib, json\n"
        "from pathlib import Path\n"
        f"d = Path({remote_dir!r})\n"
        "d.mkdir(parents=True, exist_ok=True)\n"
        f"p = d / {name!r}\n"
        "ok, sha, sz = False, '', 0\n"
        "if p.is_file():\n"
        "    sz = p.stat().st_size\n"
        f"    if sz == {expected_size}:\n"
        "        h = hashlib.sha256()\n"
        "        with p.open('rb') as f:\n"
        "            for c in iter(lambda: f.read(1048576), b''):\n"
        "                h.update(c)\n"
        "        sha = h.hexdigest()\n"
        f"        ok = (sha == {expected_sha!r})\n"
        "parts = [x.name for x in d.glob('.*.part.*')]\n"
        "print('BEGIN_CHK_JSON')\n"
        "print(json.dumps({'ok': ok, 'size': sz, 'sha256': sha, 'parts': parts}))\n"
        "print('END_CHK_JSON')\n"
    )
    return _ssh_py(base, code, "CHK", timeout=25)


def _upload_one(
    ssh_bin: str,
    scp_bin: str,
    base: list[str],
    key_path: str,
    entry_host: str,
    entry_port: int,
    entry_user: str,
    proxy_worker_ip: str,
    proxy_worker_port: int,
    local_path: Path,
    remote_dir: str,
    remote_name: str,
) -> dict:
    expected_size = local_path.stat().st_size
    expected_sha = _sha256_file(local_path)
    chk = _remote_check(base, remote_dir, remote_name, expected_size, expected_sha)
    if chk.get("rc") == 0 and chk.get("data", {}).get("ok"):
        return {"name": remote_name, "action": "skipped_exact_match", "size": expected_size, "sha256": expected_sha}

    remote_tmp = f"{remote_dir}/.{remote_name}.part.{expected_sha[:10]}"
    remote_dst = f"{remote_dir}/{remote_name}"
    method = "none"
    err_notes = []

    # Primary: ProxyCommand -W via entry gateway to worker-1 (bypasses worker-0 MOTD)
    if proxy_worker_ip and Path(scp_bin).is_file():
        proxy_cmd = (
            f"{ssh_bin} -F none -i {key_path} -p {entry_port} "
            f"-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null "
            f"-o BatchMode=yes -o IdentitiesOnly=yes -o LogLevel=ERROR "
            f"-W %h:%p {entry_user}@{entry_host}"
        )
        # Ensure posix quotes for Git-for-Windows OpenSSH ProxyCommand if paths have spaces
        proxy_cmd_q = (
            f'"{ssh_bin}" -F none -i "{key_path}" -p {entry_port} '
            f'-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
            f'-o BatchMode=yes -o IdentitiesOnly=yes -o LogLevel=ERROR '
            f'-W %h:%p {entry_user}@{entry_host}'
        )
        scp_argv = [
            scp_bin, "-F", "none", "-i", key_path, "-P", str(proxy_worker_port),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "LogLevel=ERROR",
            "-o", f"ProxyCommand={proxy_cmd_q}",
            str(local_path), f"root@{proxy_worker_ip}:{remote_tmp}",
        ]
        try:
            p = subprocess.run(scp_argv, capture_output=True, timeout=120)
            if p.returncode == 0:
                method = "scp_proxy_w1"
            else:
                err_notes.append(f"scp_rc={p.returncode}:{_clean(p.stderr.decode('utf-8','replace'), 180)}")
        except Exception as exc:
            err_notes.append(f"scp_exc:{_clean(exc, 180)}")
        _ = proxy_cmd

    # Fallback: python stdin pipe over ssh (explicit stdin.close(), bounded timeout)
    if method == "none":
        try:
            p = subprocess.Popen(
                base + [f"cat > {remote_tmp!r}"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            data = local_path.read_bytes()
            so, se = p.communicate(input=data, timeout=120)
            if p.returncode == 0:
                method = "ssh_stdin"
            else:
                err_notes.append(f"stdin_rc={p.returncode}:{_clean(se.decode('utf-8','replace'), 180)}")
        except Exception as exc:
            err_notes.append(f"stdin_exc:{_clean(exc, 180)}")

    if method == "none":
        return {"name": remote_name, "action": "failed_upload", "errors": err_notes, "prev_chk": chk.get("data")}

    ver_code = (
        "import hashlib, json, os\n"
        "from pathlib import Path\n"
        f"t = Path({remote_tmp!r})\n"
        f"dst = Path({remote_dst!r})\n"
        "ok, sz, dig = False, 0, ''\n"
        "if t.is_file():\n"
        "    h = hashlib.sha256()\n"
        "    with t.open('rb') as f:\n"
        "        for c in iter(lambda: f.read(1048576), b''):\n"
        "            h.update(c)\n"
        "    sz, dig = t.stat().st_size, h.hexdigest()\n"
        f"    ok = (sz == {expected_size} and dig == {expected_sha!r})\n"
        "    if ok:\n"
        "        os.replace(t, dst)\n"
        "print('BEGIN_VER_JSON')\n"
        "print(json.dumps({'ok': ok, 'size': sz, 'sha256': dig}))\n"
        "print('END_VER_JSON')\n"
    )
    ver = _ssh_py(base, ver_code, "VER", timeout=30)
    if ver.get("rc") == 0 and ver.get("data", {}).get("ok"):
        return {"name": remote_name, "action": "uploaded_verified", "method": method, "size": expected_size, "sha256": expected_sha}
    return {"name": remote_name, "action": "failed_verify", "method": method, "errors": err_notes, "verify": ver}


def _build_remote_setup(ws_root: str, wheel_name: str, pangu_tar_name: str, worker_ips: list[str], ssh_port: int) -> str:
    return (
        "import concurrent.futures, json, os, shutil, subprocess, tarfile\n"
        "from pathlib import Path\n"
        f"ws_root = Path({ws_root!r})\n"
        "pkgs = ws_root / 'pkgs'\n"
        f"whl = pkgs / {wheel_name!r}\n"
        f"ptar = pkgs / {pangu_tar_name!r}\n"
        "psrc = ws_root / 'pangu-source'\n"
        f"worker_ips = {worker_ips!r}\n"
        f"ssh_port = {ssh_port!r}\n"
        "def run(argv, timeout=60):\n"
        "    try:\n"
        "        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)\n"
        "        return p.returncode, (p.stdout or '').strip(), (p.stderr or '').strip()\n"
        "    except Exception as e:\n"
        "        return -1, '', str(e)\n"
        "out = {'ws_root': str(ws_root)}\n"
        "marker = psrc / '.extracted_ok'\n"
        "if not marker.is_file():\n"
        "    stage = ws_root / 'pangu-source.unpack'\n"
        "    if stage.exists():\n"
        "        shutil.rmtree(stage)\n"
        "    stage.mkdir(parents=True, exist_ok=True)\n"
        "    with tarfile.open(ptar, 'r:gz') as tf:\n"
        "        tf.extractall(stage)\n"
        "    items = [p for p in stage.iterdir() if p.name != '__MACOSX']\n"
        "    if len(items) == 1 and items[0].is_dir():\n"
        "        root_dir = items[0]\n"
        "        if psrc.exists():\n"
        "            shutil.rmtree(psrc)\n"
        "        root_dir.rename(psrc)\n"
        "        shutil.rmtree(stage, ignore_errors=True)\n"
        "    else:\n"
        "        if psrc.exists():\n"
        "            shutil.rmtree(psrc)\n"
        "        stage.rename(psrc)\n"
        "    marker.write_text('ok\\n', encoding='utf-8')\n"
        "out['pangu_top'] = sorted(p.name for p in psrc.iterdir())[:40]\n"
        "interesting = []\n"
        "for pat in ('*.py', '*.sh', '*.md', 'config/**/*.yaml', 'PanGu/monitor/*.py', 'examples/**/*.sh'):\n"
        "    for f in sorted(psrc.glob(pat)):\n"
        "        if f.is_file():\n"
        "            interesting.append(str(f.relative_to(psrc)))\n"
        "out['pangu_files'] = interesting[:60]\n"
        "tc = psrc / 'PanGu/monitor/tilexr_capture.py'\n"
        "if tc.is_file():\n"
        "    out['tilexr_capture_head'] = tc.read_text(encoding='utf-8', errors='replace')[:1400]\n"
        "yt = psrc / 'config/yaml_template/train_template.yaml'\n"
        "if yt.is_file():\n"
        "    lines = yt.read_text(encoding='utf-8', errors='replace').splitlines()\n"
        "    hits = [i for i, ln in enumerate(lines) if 'tilexr' in ln.lower()]\n"
        "    if hits:\n"
        "        s = max(0, hits[0] - 2)\n"
        "        out['yaml_tilexr'] = '\\n'.join(lines[s:s+18])\n"
        "_, py_st, _ = run(['python3', '-c', 'import sys, torch, torch_npu; print(sys.executable, sys.version.split()[0], torch.__version__, torch_npu.__version__)'])\n"
        "out['py_stack'] = py_st[:250]\n"
        "def setup_worker(item):\n"
        "    idx, ip = item\n"
        "    inner = (\n"
        "        'import inspect, json, os, subprocess, sys\\n'\n"
        "        'from pathlib import Path\\n'\n"
        "        'pkgs = Path(' + repr(str(pkgs)) + ')\\n'\n"
        "        'whl = Path(' + repr(str(whl)) + ')\\n'\n"
        "        'list(pkgs.iterdir())\\n'\n"
        "        'smi = subprocess.run([\"npu-smi\",\"info\"], capture_output=True, text=True, timeout=10).stdout\\n'\n"
        "        'idle = sum(1 for ln in smi.splitlines() if \"No running processes found in NPU\" in ln)\\n'\n"
        "        'busy = [ln.strip() for ln in smi.splitlines() if \"python\" in ln.lower() and ln.startswith(\"|\")][:4]\\n'\n"
        "        'pip = subprocess.run([sys.executable, \"-m\", \"pip\", \"install\", \"--no-deps\", \"--force-reinstall\", str(whl)], capture_output=True, text=True, timeout=60)\\n'\n"
        "        'plib = subprocess.run([\"tilexr-straggler\", \"probe-lib\"], capture_output=True, text=True, timeout=15)\\n'\n"
        "        'imp = subprocess.run([sys.executable, \"-c\", \"import tilexr_straggler, inspect; print(inspect.getfile(tilexr_straggler))\"], capture_output=True, text=True, timeout=15)\\n'\n"
        "        'print(\"BEGIN_WK\")\\n'\n"
        "        'print(json.dumps({\"host\": os.uname().nodename, \"idle\": idle, \"busy\": busy, \"py\": sys.executable, \"pip_rc\": pip.returncode, \"pip_err\": pip.stderr[-200:], \"probe_lib\": plib.stdout.strip(), \"probe_rc\": plib.returncode, \"pkg\": imp.stdout.strip()}))\\n'\n"
        "        'print(\"END_WK\")\\n'\n"
        "    )\n"
        "    if idx == 0:\n"
        "        argv = ['python3', '-B', '-']\n"
        "    else:\n"
        "        argv = ['ssh', '-F', 'none', '-T', '-i', '/root/.ssh/id_rsa', '-p', str(ssh_port),\n"
        "                '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',\n"
        "                '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'LogLevel=ERROR',\n"
        "                'root@' + ip, 'python3 -B -']\n"
        "    try:\n"
        "        p = subprocess.run(argv, input=inner, capture_output=True, text=True, timeout=90)\n"
        "        so = (p.stdout or '').replace('\\r', '')\n"
        "        if 'BEGIN_WK' in so and 'END_WK' in so:\n"
        "            return str(idx), {'ip': ip, 'rc': p.returncode, 'data': json.loads(so.split('BEGIN_WK', 1)[1].split('END_WK', 1)[0].strip())}\n"
        "        return str(idx), {'ip': ip, 'rc': p.returncode, 'err': (p.stderr or '')[-250:], 'tail': so[-250:]}\n"
        "    except Exception as e:\n"
        "        return str(idx), {'ip': ip, 'rc': -1, 'err': str(e)[:200]}\n"
        "workers_res = {}\n"
        "with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:\n"
        "    for k, v in ex.map(setup_worker, list(enumerate(worker_ips))):\n"
        "        workers_res[k] = v\n"
        "out['workers'] = workers_res\n"
        "ldd_res = {}\n"
        "plib_p = workers_res.get('0', {}).get('data', {}).get('probe_lib', '')\n"
        "if plib_p and Path(plib_p).is_file():\n"
        "    lib_dir = Path(plib_p).parent\n"
        "    for so in sorted(lib_dir.glob('*.so')):\n"
        "        rc, lo, le = run(['ldd', str(so)], timeout=15)\n"
        "        missing = [ln.strip() for ln in lo.splitlines() if 'not found' in ln]\n"
        "        _, ro, _ = run(['readelf', '-d', str(so)], timeout=15)\n"
        "        rpaths = [ln.strip() for ln in ro.splitlines() if 'RPATH' in ln or 'RUNPATH' in ln]\n"
        "        _, nm_o, _ = run(['nm', '-D', '-u', str(so)], timeout=15)\n"
        "        undef_txr = [ln.strip() for ln in nm_o.splitlines() if 'TileXR' in ln or 'spdlog' in ln or 'fmt' in ln]\n"
        "        ldd_res[so.name] = {'rc': rc, 'missing': missing, 'rpaths': rpaths, 'undef_txr_count': len(undef_txr), 'undef_txr_sample': undef_txr[:8], 'err': le[:150]}\n"
        "out['ldd_audit'] = ldd_res\n"
        "rt_src = Path('/user/config/jobstart_hccl.json')\n"
        "if rt_src.is_file():\n"
        "    tbl = json.loads(rt_src.read_bytes())\n"
        "    rl32 = [d for d in tbl.get('rank_list', []) if 0 <= int(str(d['rank_id'])) < 32]\n"
        "    rt32 = dict(tbl)\n"
        "    rt32['rank_count'] = str(len(rl32))\n"
        "    rt32['rank_list'] = rl32\n"
        "    rt32_p = ws_root / 'jobstart_hccl_32p.json'\n"
        "    rt32_p.write_text(json.dumps(rt32), encoding='utf-8')\n"
        "    out['rt32_count'] = len(rl32)\n"
        "    out['rt32_path'] = str(rt32_p)\n"
        "print('BEGIN_STG_JSON')\n"
        "print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))\n"
        "print('END_STG_JSON')\n"
    )


def _build_nb_check() -> str:
    return (
        "import json, subprocess\n"
        "smi = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=10).stdout\n"
        "idle = sum(1 for ln in smi.splitlines() if 'No running processes found in NPU' in ln)\n"
        "busy = [ln.strip() for ln in smi.splitlines() if 'python' in ln.lower() and ln.startswith('|')][:8]\n"
        "print('BEGIN_NB_JSON')\n"
        "print(json.dumps({'idle': idle, 'busy_count': len(busy), 'busy_head': busy[:2]}, ensure_ascii=True))\n"
        "print('END_NB_JSON')\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        scp_bin = args.get("scp_bin") or str(Path(ssh_bin).with_name("scp.EXE"))
        if not Path(scp_bin).is_file():
            scp_bin = shutil.which("scp") or scp_bin
        base = _ssh_base(ssh_bin, args["key_path"], args["entry_host"], int(args["entry_port"]), args.get("entry_user", "root"))
        ws_root = args["ws_root"]
        pkgs_dir = f"{ws_root}/pkgs"
        worker_ips = args["worker_ips"]
        proxy_ip = worker_ips[1] if len(worker_ips) > 1 else ""
        wport = int(args.get("worker_ssh_port", 2222))

        uploads = []
        for local_str in args["upload_files"]:
            lp = Path(local_str)
            uploads.append(
                _upload_one(
                    ssh_bin, scp_bin, base, args["key_path"],
                    args["entry_host"], int(args["entry_port"]), args.get("entry_user", "root"),
                    proxy_ip, wport, lp, pkgs_dir, lp.name,
                )
            )
        res: dict = {"uploads": uploads}
        if all(u["action"] in ("skipped_exact_match", "uploaded_verified") for u in uploads):
            setup_code = _build_remote_setup(
                ws_root,
                Path(args["wheel_file"]).name,
                Path(args["pangu_tar"]).name,
                worker_ips,
                wport,
            )
            res["setup"] = _ssh_py(base, setup_code, "STG", timeout=180)
        if args.get("nb_port"):
            nb_base = _ssh_base(ssh_bin, args["key_path"], args["entry_host"], int(args["nb_port"]), args.get("nb_user", "ma-user"))
            res["nb_status"] = _ssh_py(nb_base, _build_nb_check(), "NB", timeout=25)
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}, ensure_ascii=True) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
