#!/usr/bin/env python3
"""Ready-to-run EP64 A/B preparation and execution script for the 141.61.92.x Pod (deepep_test + CANN 9.3.0)."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import re
import shlex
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
MASTER_DATA_IP = "173.27.4.183"
HANDOVER_DIR = "/var/tmp/megamoe_v43_bundle_d6ecda16"
STAGED_SRC = f"{HANDOVER_DIR}/staged_src"
CONTAINER_NAME = "deepep_test"
ENV_FILE = "/opt/deepgemm-ep64/etc/worker-env.sh"
PYTHON_BIN = "/usr/local/python3.12.16/bin/python3"
CTR_WORK_ROOT = "/workspace/megamoe_sentinel_v51_7c68845"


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


CHECK_ALL_CTRL_PY = r"""
import concurrent.futures, json, re, shlex, subprocess, sys

hosts = json.loads(sys.argv[1])
cname = sys.argv[2]
do_start = sys.argv[3] == '1'
master = hosts[0]

def host_cmd(host, argv):
    if host == master:
        return argv
    return ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', 'root@' + host, shlex.join(argv)]

node_script = (
    "import json, re, subprocess, sys\n"
    "cname, do_start = sys.argv[1], sys.argv[2] == '1'\n"
    "busy = []\n"
    "for dev in range(8):\n"
    "    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)], capture_output=True, text=True, timeout=8)\n"
    "    if p.returncode != 0 or 'No process in device.' not in p.stdout or re.search(r'Process id\\s*:', p.stdout, re.I):\n"
    "        busy.append(dev)\n"
    "di = subprocess.run(['docker', 'inspect', '-f', '{{.State.Status}}', cname], capture_output=True, text=True, timeout=10)\n"
    "st = di.stdout.strip() if di.returncode == 0 else 'missing'\n"
    "if do_start and st in ('exited', 'created'):\n"
    "    subprocess.run(['docker', 'start', cname], capture_output=True, text=True, timeout=20)\n"
    "    di2 = subprocess.run(['docker', 'inspect', '-f', '{{.State.Status}}', cname], capture_output=True, text=True, timeout=10)\n"
    "    st = di2.stdout.strip() if di2.returncode == 0 else st\n"
    "print(json.dumps({'busy': busy, 'container': st}))\n"
)

def check_one(host):
    p = subprocess.run(host_cmd(host, ['python3', '-c', node_script, cname, '1' if do_start else '0']),
                       capture_output=True, text=True, timeout=60)
    raw = (p.stdout or '').strip()
    return host, (json.loads(raw) if p.returncode == 0 and raw else {'busy': [-1], 'container': 'err'})

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    nodes = dict(pool.map(check_one, hosts))
all_idle = all(not v.get('busy') for v in nodes.values())
print(json.dumps({'status': 'PASS', 'all_idle': all_idle, 'npu_work_started': False, 'nodes': nodes}, ensure_ascii=False))
"""

PREPARE_CTRL_PY = r"""
import concurrent.futures, json, pathlib, re, shlex, subprocess, sys, time

hosts = json.loads(sys.argv[1])
staged_src = pathlib.Path(sys.argv[2])
bundle_name = sys.argv[3]
revisions = json.loads(sys.argv[4])
ctr_root = sys.argv[5]
env_file = sys.argv[6]
py_bin = sys.argv[7]
cname = sys.argv[8]
master = hosts[0]

def host_cmd(host, argv):
    if host == master:
        return argv
    return ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', 'root@' + host, shlex.join(argv)]

def ctr_cmd(host, argv):
    return host_cmd(host, ['docker', 'exec', '-i', cname, *argv])

def run_ok(argv, stdin_file=None, timeout=600):
    if stdin_file is not None:
        with open(stdin_file, 'rb') as f:
            p = subprocess.run(argv, stdin=f, capture_output=True, text=True, timeout=timeout)
    else:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        tail = ((p.stdout or '') + '\n' + (p.stderr or '')).splitlines()[-12:]
        raise RuntimeError(f'rc={p.returncode}:' + ' | '.join(l[:140] for l in tail))
    return p.stdout

# 1. Copy staged bundles & elfutils headers into master container
run_ok(ctr_cmd(master, ['mkdir', '-p', f'{ctr_root}/bundles', f'{ctr_root}/elfutils-inc']), timeout=20)
tmp_stage = pathlib.Path('/tmp/megamoe_stage_tmp')
tmp_stage.mkdir(parents=True, exist_ok=True)
for bname in (bundle_name, 'deep-jit.bundle', 'magic_enum.bundle'):
    src_b = tmp_stage / bname if (tmp_stage / bname).is_file() else (staged_src / bname)
    if not src_b.is_file():
        raise RuntimeError(f'missing_bundle:{src_b}')
    run_ok(['docker', 'cp', str(src_b), f'{cname}:{ctr_root}/bundles/{bname}'], timeout=30)

hdr_tar = staged_src.parent / 'base-timer0-hostssh4-headers.tar'
run_ok(ctr_cmd(master, ['tar', '-xf', '-', '-C', f'{ctr_root}/elfutils-inc']), stdin_file=hdr_tar, timeout=30)
run_ok(ctr_cmd(master, ['test', '-f', f'{ctr_root}/elfutils-inc/usr/include/elfutils/libdwfl.h']), timeout=15)

# 2. Unpack worktrees + submodules + pre-package each revision inside master container (CPU-only)
prepared = []
for variant, rev in revisions.items():
    t0 = time.monotonic()
    unpack_sh = f'''set -euo pipefail
mkdir -p {shlex.quote(ctr_root)}
if [[ ! -d {shlex.quote(ctr_root)}/repo/.git ]]; then
    git clone --no-checkout {shlex.quote(ctr_root)}/bundles/{shlex.quote(bundle_name)} {shlex.quote(ctr_root)}/repo
else
    git -C {shlex.quote(ctr_root)}/repo fetch {shlex.quote(ctr_root)}/bundles/{shlex.quote(bundle_name)} '+refs/heads/*:refs/heads/*'
fi
wt={shlex.quote(ctr_root)}/{shlex.quote(variant)}
if [[ ! -e "$wt/.git" ]]; then
    git -C {shlex.quote(ctr_root)}/repo worktree add --detach "$wt" {shlex.quote(rev)}
else
    git -C "$wt" checkout --detach -f {shlex.quote(rev)}
fi
test "$(git -C "$wt" rev-parse HEAD)" = {shlex.quote(rev)}
for pair in "third-party/deep-jit:deep-jit.bundle" "third-party/magic_enum:magic_enum.bundle"; do
    sub="${{pair%%:*}}"
    bn="${{pair##*:}}"
    if [[ ! -e "$wt/$sub/.git" ]]; then
        rm -rf "$wt/$sub"
        mkdir -p "$(dirname "$wt/$sub")"
        git clone {shlex.quote(ctr_root)}/bundles/"$bn" "$wt/$sub"
    fi
done
source {shlex.quote(env_file)}
export CPATH={shlex.quote(ctr_root)}/elfutils-inc/usr/include${{CPATH:+:$CPATH}}
cache="$wt/.megamoe-runs/code"
timeout -k 10 540 bash "$wt/scripts/package_megamoe_run.sh" "$wt" {shlex.quote(rev)} {shlex.quote(py_bin)} "$cache"
'''
    out = run_ok(ctr_cmd(master, ['bash', '-c', unpack_sh]), timeout=600)
    snap = out.strip().splitlines()[-1]
    if not re.search(rev + r'-[0-9a-f]{64}$', snap):
        raise RuntimeError(f'bad_snap:{snap[:120]}')

    # Stream snapshot tarball to all 7 peers and verify import on all 8 nodes
    tmp_tar = tmp_stage / f'snap-{variant}.tar.gz'
    run_ok(['docker', 'cp', f'{cname}:{snap}.tar.gz', str(tmp_tar)], timeout=90)
    snap_parent = str(pathlib.Path(snap).parent)
    q_snap = shlex.quote(snap)
    q_parent = shlex.quote(snap_parent)

    def sync_and_verify(item):
        rk, host = item
        if rk > 0:
            ex = subprocess.run(ctr_cmd(host, ['test', '-d', snap]), capture_output=True, text=True, timeout=30)
            if ex.returncode != 0:
                inst = (
                    f'set -eu; mkdir -p {q_parent}; '
                    f'tmp=$(mktemp -d {q_parent}/.receive.XXXXXXXX); '
                    'trap \'rm -rf -- "$tmp"\' EXIT; tar -xzf - -C "$tmp"; '
                    f'mv -T "$tmp" {q_snap} || test -d {q_snap}'
                )
                run_ok(ctr_cmd(host, ['bash', '-c', inst]), stdin_file=tmp_tar, timeout=120)
        chk = (
            f'source {shlex.quote(env_file)} && cd {q_snap} && '
            'export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}" && '
            + shlex.join(['timeout', '60', py_bin, '-c',
                          'import pathlib, deep_gemm; '
                          'assert pathlib.Path(deep_gemm._C.__file__).resolve().parent == pathlib.Path.cwd() / "deep_gemm"'])
        )
        try:
            run_ok(ctr_cmd(host, ['bash', '-c', chk]), timeout=90)
        except Exception as exc:
            raise RuntimeError(f'{host}:{exc}') from exc
        return host, 'ok'

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        node_ok = dict(pool.map(sync_and_verify, enumerate(hosts)))
    tmp_tar.unlink(missing_ok=True)
    prepared.append({'variant': variant, 'commit': rev, 'snapshot': pathlib.Path(snap).name, 'nodes_ok': len(node_ok), 'elapsed_s': round(time.monotonic() - t0, 2)})

print(json.dumps({'status': 'PASS', 'npu_work_started': False, 'prepared': prepared}, ensure_ascii=False))
"""

RUN_CTRL_PY = r"""
import concurrent.futures, csv, importlib.util, json, os, pathlib, re, shlex, shutil, subprocess, sys, time
from types import SimpleNamespace

hosts = json.loads(sys.argv[1])
master_data_ip = sys.argv[2]
variant = sys.argv[3]
revision = sys.argv[4]
timer_mode = int(sys.argv[5])
bs_list = json.loads(sys.argv[6])
combine_policy = sys.argv[7]
routing = sys.argv[8]
run_tag = sys.argv[9]
timeout_s = int(sys.argv[10])
port = int(sys.argv[11])
ctr_root = sys.argv[12]
env_file = sys.argv[13]
py_bin = sys.argv[14]
cname = sys.argv[15]
results_root = pathlib.Path(sys.argv[16])
verify_accuracy = len(sys.argv) > 17 and sys.argv[17] == '1'
extra_env = json.loads(sys.argv[18]) if len(sys.argv) > 18 and sys.argv[18] else {}

master = hosts[0]
repo = pathlib.Path(ctr_root) / variant
def pick_results_root(preferred):
    cands = [preferred, pathlib.Path('/home/ep64-megamoe-c01b11/results/pod92_ab'), pathlib.Path('/data/megamoe_ab_results'), pathlib.Path('/tmp/megamoe_ab_results')]
    best, best_free = preferred, -1
    for c in cands:
        probe = c
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        try:
            free = shutil.disk_usage(probe).free
            if c == preferred and free >= 2 * 1024**3:
                return preferred
            if free > best_free:
                best, best_free = c, free
        except Exception:
            pass
    return best
results_root = pick_results_root(results_root)
out_parent = results_root / run_tag
out_parent.mkdir(parents=True, exist_ok=True)
launcher_dir = out_parent / 'launcher'
(launcher_dir / 'scripts').mkdir(parents=True, exist_ok=True)
(launcher_dir / 'tests').mkdir(parents=True, exist_ok=True)

def host_cmd(host, argv):
    if host == master:
        return argv
    return ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', 'root@' + host, shlex.join(argv)]

def ctr_cmd(host, argv):
    return host_cmd(host, ['docker', 'exec', '-i', cname, *argv])

def shell(host, command, *, local):
    # Override MASTER_ADDR with fast data-plane IP while SSH uses management IP
    patched = command.replace(f'MASTER_ADDR={master}', f'MASTER_ADDR={master_data_ip}')
    if extra_env:
        exports = ' && '.join(f'export {k}={shlex.quote(str(v))}' for k, v in extra_env.items())
        if f'source {env_file}' in patched:
            patched = patched.replace(f'source {env_file}', f'source {env_file} && {exports}', 1)
        else:
            patched = f'{exports} && {patched}'
    if verify_accuracy:
        patched = patched.replace('--skip-baseline', '--skip-baseline-timing')
    return ctr_cmd(master if local else host, ['bash', '-c', patched])

def check_occ(host):
    chk = (
        'for d in 0 1 2 3 4 5 6 7; do '
        's=$(LC_ALL=C timeout 6 npu-smi info -t proc-mem -i "$d" 2>/dev/null) || { echo unk; continue; }; '
        'if grep -qi "Process id" <<< "$s"; then echo busy; '
        'elif grep -Fq "No process in device." <<< "$s"; then echo idle; else echo unk; fi; done'
    )
    p = subprocess.run(host_cmd(host, ['bash', '-c', chk]), capture_output=True, text=True, timeout=65)
    st = [l for l in (p.stdout or '').splitlines() if l in ('idle', 'busy', 'unk')]
    return {'idle': st.count('idle'), 'busy': st.count('busy'), 'unk': st.count('unk')}

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    occ = dict(zip(hosts, pool.map(check_occ, hosts)))
if any(v['idle'] != 8 for v in occ.values()):
    print(json.dumps({'status': 'BUSY', 'npu_work_started': False, 'occupancy': occ}, ensure_ascii=False))
    sys.exit(0)

for name in ('scripts/run_megamoe_ep64.py', 'tests/ep64-clock-align.default'):
    subprocess.run(['docker', 'cp', f'{cname}:{repo / name}', str(launcher_dir / name)], check=True, timeout=30)

spec = importlib.util.spec_from_file_location('launcher', launcher_dir / 'scripts/run_megamoe_ep64.py')
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)

def prepare(args, output):
    cache = repo / '.megamoe-runs/code'
    inc = f'{ctr_root}/elfutils-inc/usr/include'
    pkg = shlex.join(['timeout', '-k', '10', '540', 'bash', str(repo / 'scripts/package_megamoe_run.sh'), str(repo), revision, py_bin, str(cache)])
    cmd = f'test "$(git -C {shlex.quote(str(repo))} rev-parse HEAD)" = {revision} && source {env_file} && export CPATH={shlex.quote(inc)}${{CPATH:+:$CPATH}} && {pkg}'
    lp = output / 'package.log'
    with lp.open('w') as f:
        subprocess.run(shell(master, cmd, local=True), stdout=f, stderr=subprocess.STDOUT, check=True, timeout=580)
    snap = pathlib.Path(lp.read_text().splitlines()[-1])
    if snap.parent != cache or not re.fullmatch(revision + r'-[0-9a-f]{64}', snap.name):
        raise RuntimeError('Unexpected snapshot path')
    q_snap, q_parent = shlex.quote(str(snap)), shlex.quote(str(snap.parent))
    arc = output / 'snapshot.tar.gz'
    subprocess.run(['docker', 'cp', f'{cname}:{snap}.tar.gz', str(arc)], check=True, timeout=90)

    def sync(item):
        rk, host = item
        def extract_snap(force=False):
            rm_cmd = f'rm -rf {q_snap}; ' if force else ''
            inst = (f'set -eu; mkdir -p {q_parent}; {rm_cmd}'
                    f'tmp=$(mktemp -d {q_parent}/.receive.XXXXXXXX); '
                    'trap \'rm -rf -- "$tmp"\' EXIT; tar -xzf - -C "$tmp"; '
                    f'mv -T "$tmp" {q_snap} || test -d {q_snap}')
            with arc.open('rb') as st:
                subprocess.run(shell(host, inst, local=False), stdin=st, check=True, timeout=120)

        extracted = False
        if rk:
            chk_dir = subprocess.run(shell(host, f'test -d {q_snap}', local=False), timeout=30)
            if chk_dir.returncode != 0:
                extract_snap(force=False)
                extracted = True
        chk = (f'source {env_file} && cd {q_snap} && export PYTHONPATH="$PWD${{PYTHONPATH:+:$PYTHONPATH}}" && '
               + shlex.join(['timeout', '60', py_bin, '-X', 'faulthandler', '-c',
                             'import pathlib, deep_gemm; assert pathlib.Path(deep_gemm._C.__file__).resolve().parent == pathlib.Path.cwd() / "deep_gemm"']))
        logp = output / f'node{rk:02d}_import.log'
        with logp.open('w') as f:
            p = subprocess.run(shell(host, chk, local=rk == 0), stdout=f, stderr=subprocess.STDOUT, timeout=80)
        if p.returncode != 0 and rk and not extracted:
            extract_snap(force=True)
            with logp.open('w') as f:
                p = subprocess.run(shell(host, chk, local=False), stdout=f, stderr=subprocess.STDOUT, timeout=80)
        if p.returncode != 0:
            tail = logp.read_text(errors='replace').splitlines()[-12:]
            raise RuntimeError(f'import_failed:{host}:rc={p.returncode}:' + ' | '.join(l[:140] for l in tail))
        return host, 'source' if rk == 0 else 'verified'

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        synced = dict(pool.map(sync, enumerate(hosts)))
    (output / 'code_sync.json').write_text(json.dumps({'commit': revision, 'snapshot': snap.name, 'nodes': synced}, indent=2) + '\n')
    arc.unlink(missing_ok=True)
    return snap

def copy_results(host, src_path, dst_path):
    dst = pathlib.Path(dst_path)
    src = pathlib.Path(src_path)
    cmd = ctr_cmd(host, ['tar', '-C', str(src.parent), '-cf', '-', src.name])
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as prod:
        with prod.stdout:
            p = subprocess.run(['tar', '-C', str(dst.parent), '-xf', '-'], stdin=prod.stdout, timeout=180)
        if p.returncode or prod.wait(timeout=10):
            raise RuntimeError(f'copy_results_failed:{host}')

def launcher_run(argv, **kwargs):
    if argv and argv[0] == 'scp':
        host, sp = argv[-2].split(':', 1)
        copy_results(host, sp, argv[-1])
        return SimpleNamespace(returncode=0)
    return subprocess.run(argv, **kwargs)

orig_launch = launcher.launch
def wrapped_launch(args, output, code):
    orig_launch(args, output, code)
    copy_results(master, output / 'node00', output / 'node00')

launcher.subprocess = SimpleNamespace(Popen=subprocess.Popen, STDOUT=subprocess.STDOUT, TimeoutExpired=subprocess.TimeoutExpired, run=launcher_run)
launcher.shell = shell
launcher.prepare_code = prepare
launcher.launch = wrapped_launch
os.environ.pop('MEGAMOE_EP64_RESTRICTED_SSH', None)
os.chdir(out_parent)

t0 = time.monotonic()
err_msg = None
try:
    sys.argv = [
        str(launcher_dir / 'scripts/run_megamoe_ep64.py'), '--hosts', *hosts, '--repo', str(repo),
        '--env-file', env_file, '--python', py_bin, '--timer', str(timer_mode),
        '--LL', '1', '--bs', *[str(b) for b in bs_list],
        '--combine-policy', combine_policy, '--routing', routing, '--clock-align', '1',
        '--clock-align-lead-us', '200000', '--port', str(port), '--timeout', str(max(300, timeout_s - 60)),
    ]
    launcher.main()
    rc = 0
except BaseException as exc:
    rc = 1
    err_msg = f'{type(exc).__name__}:{str(exc)[:220]}'
elapsed = round(time.monotonic() - t0, 2)

out_dirs = sorted(out_parent.glob(f'megamoe_ep*_timer{timer_mode}_*'))
out_dir = out_dirs[-1] if out_dirs else None
rep = {'status': 'PASS' if rc == 0 else 'FAIL', 'rc': rc, 'variant': variant, 'commit': revision,
       'timer': timer_mode, 'bs': bs_list, 'elapsed_s': elapsed, 'output_dir': str(out_dir) if out_dir else None}
if err_msg:
    rep['err'] = err_msg

if out_dir and out_dir.is_dir():
    pct_f = out_dir / 'rank_max_percentiles.csv'
    if pct_f.is_file():
        with pct_f.open() as f:
            rows = list(csv.DictReader(f))
        for idx, row in enumerate(rows, 1):
            bs = int(row['tokens_per_rank'])
            maxima, ok = None, 0
            for rk in range(len(hosts) * 8):
                cp = out_dir / f'node{rk // 8:02d}' / f'case{idx:03d}_bs{bs}_shared1' / f'rank{rk:04d}_msprof.csv'
                if cp.is_file():
                    with cp.open(newline='') as cf:
                        durs = [float(r['duration_us']) for r in csv.DictReader(cf)]
                    if len(durs) == 30:
                        ok += 1
                        maxima = durs if maxima is None else [max(a, b) for a, b in zip(maxima, durs)]
            if maxima and ok == len(hosts) * 8:
                row['mean_us'] = f'{sum(maxima)/len(maxima):.3f}'
                row['verified_ranks'] = ok
        rep['rank_max_percentiles'] = rows

    tsum_f = out_dir / 'timer_summary.json'
    if tsum_f.is_file():
        tsum = json.loads(tsum_f.read_text(encoding='utf-8'))
        by_case = {}
        for row in tsum:
            tok = str(row.get('tokens_per_rank', ''))
            rk = int(row.get('rank', -1))
            ku = row.get('kernel_us')
            if tok and ku is not None:
                by_case.setdefault(tok, []).append((float(ku), rk))
        ck, cs = {}, {}
        for tok, vals in sorted(by_case.items(), key=lambda kv: int(kv[0])):
            vals.sort()
            s_us, s_rk = vals[-1]
            ck[tok] = {'ranks': len(vals), 'min': round(vals[0][0], 2), 'p50': round(vals[len(vals)//2][0], 2), 'max': round(s_us, 2), 'slowest_rank': s_rk}
            bs_i = int(tok)
            cidx = (bs_list.index(bs_i) + 1) if bs_i in bs_list else 1
            tdir = out_dir / f'node{s_rk // 8:02d}' / f'case{cidx:03d}_bs{bs_i}_shared1'
            tcsv, tjson = tdir / f'rank{s_rk:04d}_timer.csv', tdir / f'rank{s_rk:04d}_timer.json'
            if tcsv.is_file() and tjson.is_file():
                meta = json.loads(tjson.read_text(encoding='utf-8')).get('metadata', {})
                cpus = float(meta.get('cycles_per_us', 50.0))
                ca = meta.get('clock_alignment') or {}
                off, orig = float(ca.get('offset_cycles', 0.0)), float(meta.get('origin_cycle', 0.0))
                fb, fcs = {}, {}
                with tcsv.open(newline='') as cf:
                    for r in csv.DictReader(cf):
                        fam = r['family']
                        sc = (float(r['start_cycle']) + off - orig) / cpus
                        ec = (float(r['end_cycle']) + off - orig) / cpus
                        if fam not in fb:
                            fb[fam] = [sc, ec]
                        else:
                            fb[fam][0] = min(fb[fam][0], sc)
                            fb[fam][1] = max(fb[fam][1], ec)
                        k = (fam, r['core'], r['lane'])
                        fcs[k] = fcs.get(k, 0.0) + max(0.0, ec - sc)
                cs[tok] = {'rank': s_rk, 'families': {f: {'s': round(st, 2), 'e': round(en, 2), 'sp': round(en - st, 2),
                           'mx': round(max((v for (f2, _, _), v in fcs.items() if f2 == f), default=0.0), 2)} for f, (st, en) in sorted(fb.items())}}
        rep['timer_kernel_us_by_case'] = ck
        rep['timer_stage_breakdown'] = cs

    if rc != 0:
        tails = {}
        for lf in ('node00.log', 'node01.log', 'node02.log', 'package.log'):
            p = out_dir / lf
            if p.is_file():
                ls = p.read_text(errors='replace').splitlines()
                tails[lf] = [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:200] for l in ls[-35:] if l.strip()]
        rep['worker_tails'] = tails

(out_parent / 'summary.json').write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding='utf-8')
print(re.sub(r'[<>|&$`]', ' ', json.dumps(rep, ensure_ascii=False))[:32000])
"""


def check_all_via_ctrl(ctrl, hosts, do_start):
    cmd = shlex.join(["python3", "-c", CHECK_ALL_CTRL_PY, json.dumps(hosts), CONTAINER_NAME, "1" if do_start else "0"])
    stdin, out, err = ctrl.exec_command(cmd, timeout=90)
    stdin.close()
    raw = out.read(16000).decode("utf-8", "replace").strip()
    rc = out.channel.recv_exit_status()
    if rc != 0 or not raw:
        et = err.read(1024).decode("utf-8", "replace").strip()
        raise RuntimeError(f"check_all_failed:rc={rc}:{et[-200:]}")
    return json.loads(raw)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    action = options.get("action", "check_idle")

    logging.disable(logging.CRITICAL)
    pod_hosts, user, password = load_pod_credentials()
    hosts = options.get("hosts", pod_hosts)

    if action == "diag_env":
        with ssh_connect_host(hosts[0], user, password, attempts=3) as ctrl:
            script = (
                "import json, pathlib, re, subprocess\n"
                "def sh(cmd):\n"
                "    p = subprocess.run(cmd, capture_output=True, text=True, timeout=20)\n"
                "    return (p.stdout + p.stderr).strip()\n"
                "df = sh(['docker', 'exec', 'deepep_test', 'df', '-h', '/', '/workspace', '/tmp', '/dev/shm'])\n"
                "ps = sh(['docker', 'exec', 'deepep_test', 'bash', '-c', 'ps aux | grep -E \"python|test_mega_moe\" | grep -v grep | head -n 20'])\n"
                "plog = sh(['docker', 'exec', 'deepep_test', 'bash', '-c', "
                "'f=$(ls -t /root/ascend/log/debug/plog/plog-*.log 2>/dev/null | head -n 6); "
                "if [ -n \"$f\" ]; then grep -hE \"ERROR|ERR|FATAL|FAIL\" $f | tail -n 40; fi'])\n"
                "dmesg_oom = sh(['bash', '-c', 'dmesg -T 2>/dev/null | grep -iE \"oom|killed process|segfault|hccl|ascend|error\" | tail -n 25'])\n"
                "wenv = sh(['docker', 'exec', 'deepep_test', 'cat', '/opt/deepgemm-ep64/etc/worker-env.sh'])\n"
                "p47732 = sh(['bash', '-c', 'ss -tlpn 2>/dev/null | grep -E \"47732|2836|6000\" || true'])\n"
                "clean = lambda s: [re.sub(r'[<>|&$`\"\\'\\r\\t]+', ' ', l).strip()[:220] for l in s.splitlines() if l.strip()]\n"
                "print(json.dumps({'df': clean(df), 'ps': clean(ps), 'wenv': clean(wenv), 'p47732': clean(p47732), 'plog': clean(plog)[:10]}, ensure_ascii=False))\n"
            )
            cmd = shlex.join(["python3", "-c", script])
            stdin, out, err = ctrl.exec_command(cmd, timeout=45)
            stdin.close()
            raw = out.read(32000).decode("utf-8", "replace").strip()
            print(re.sub(r"[<>|&$`]", " ", raw)[:32000])
        return 0

    if action == "verify_vs_base":
        bs_list = list(options.get("bs", [256, 512, 1024]))
        num_runs = int(options.get("num_runs", 10))
        port_base = int(options.get("port", 28385))
        hccl_base = int(options.get("hccl_base_port", 60732))
        cand_variant = options.get("variant", "v8")
        cand_commit = options["expected_commit"]
        base_commit = options.get("base_commit", "c69b0dae5f113b6dceb33c0649cac13241c26c5d")
        wait_idle_s = int(options.get("wait_idle_s", 1800))
        poll_interval_s = int(options.get("poll_interval_s", 25))

        worker_py = r"""
import hashlib, json, os, pathlib, sys
import torch, torch.distributed as dist, torch_npu
sys.path.insert(0, os.getcwd())
sys.path.insert(0, os.path.join(os.getcwd(), 'tests'))
import deep_gemm
from deep_gemm.mega.pod_union_policy import select_pod_union_flash_policy
from tests.test_mega_moe import MegaMoECase

def worker(local_rank, args):
    node_rank, num_nodes, bs_list, num_runs, out_dir = args
    rank = node_rank * 8 + local_rank
    world = num_nodes * 8
    os.environ['RANK'] = str(rank)
    os.environ['WORLD_SIZE'] = str(world)
    os.environ['LOCAL_RANK'] = str(local_rank)
    torch.npu.set_device(local_rank)
    dist.init_process_group(backend='hccl', rank=rank, world_size=world)
    group = dist.group.WORLD
    H, I, E, topk, shared, clamp = 5120, 2304, 384, 6, 1, 10.0
    max_bs = max(bs_list)
    policies = {bs: select_pod_union_flash_policy(bs, ep=world, local_ranks=8, hidden=H, intermediate_hidden=I,
                                                  experts=E, topk=topk, shared=shared, low_latency=True) for bs in bs_list}
    rank_hosts = [r // 8 for r in range(world)]
    bases = {}
    for union_sync in (None, 'v5'):
        bs_for_sync = [bs for bs in bs_list if policies[bs].union_sync == union_sync]
        if not bs_for_sync:
            continue
        base = deep_gemm.SymmBuffer(group, E, max(bs_for_sync), topk, H, I,
                                    num_shared_experts=shared, union_sync=union_sync,
                                    union_port_ids=rank_hosts if union_sync else None)
        if any(policies[bs].combine_urma for bs in bs_for_sync):
            base.prepare_combine_urma(rank_hosts)
        bases[union_sync] = base
    case = MegaMoECase(group, H, I, E, topk, max_bs, shared, activation_clamp=clamp, with_baseline=False,
                       base=bases[policies[max_bs].union_sync], routing='balanced', rms_norm=False, out_dtype=torch.bfloat16)
    records = {}
    for bs in bs_list:
        pol = policies[bs]
        torch.npu.synchronize()
        dist.barrier(group)
        case.buffer.destroy()
        case.combine_urma = pol.combine_urma
        case.buffer = deep_gemm.SymmBuffer(group, E, bs, topk, H, I, num_shared_experts=shared, base=bases[pol.union_sync])
        stats = torch.arange(E // world, device='npu', dtype=torch.int32) + 17
        exp_stats = stats.clone()
        bs_recs = []
        for r in range(num_runs):
            seed_offset = r % 2
            case.create_inputs(bs, seed_offset=seed_offset)
            case.y.fill_(float('nan'))
            torch.npu.synchronize()
            dist.barrier(group)
            out = case.run_fused(stats, use_rms_norm=False, low_latency=True)
            torch.npu.synchronize()
            dist.barrier(group)
            u16 = out.cpu().view(torch.uint16).numpy()
            f32 = out.float().cpu()
            n_nan = int(torch.isnan(f32).sum().item())
            n_inf = int(torch.isinf(f32).sum().item())
            n_sent = int((u16 == 0xffff).sum())
            digest = hashlib.sha256(u16.tobytes()).hexdigest()[:16]
            counts = torch.zeros(E, device='npu', dtype=torch.int32)
            idx = case.topk_idx.reshape(-1)
            counts.scatter_add_(0, idx.to(torch.int64), torch.ones_like(idx, dtype=torch.int32))
            dist.all_reduce(counts, group=group)
            exp_stats += counts[rank * (E // world):(rank + 1) * (E // world)]
            stats_ok = bool(torch.equal(stats, exp_stats))
            bs_recs.append({'r': r, 's': seed_offset, 'sha': digest, 'nan': n_nan, 'inf': n_inf, 'sent': n_sent, 'stats_ok': stats_ok})
        records[str(bs)] = bs_recs
    p = pathlib.Path(out_dir) / f'rank{rank:04d}.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(records))
    dist.barrier(group)
    case.destroy()
    for b in bases.values():
        b.destroy()
    dist.destroy_process_group()

if __name__ == '__main__':
    node_rank = int(sys.argv[1])
    num_nodes = int(sys.argv[2])
    bs_list = json.loads(sys.argv[3])
    num_runs = int(sys.argv[4])
    out_dir = sys.argv[5]
    torch.multiprocessing.spawn(worker, args=((node_rank, num_nodes, bs_list, num_runs, out_dir),), nprocs=8)
"""

        ctrl_verify_py = r"""
import concurrent.futures, json, pathlib, shlex, subprocess, sys, time

hosts = json.loads(sys.argv[1])
master_data_ip = sys.argv[2]
bs_list = json.loads(sys.argv[3])
num_runs = int(sys.argv[4])
port_base = int(sys.argv[5])
hccl_base = int(sys.argv[6])
variants = json.loads(sys.argv[7])
ctr_root = sys.argv[8]
env_file = sys.argv[9]
py_bin = sys.argv[10]
cname = sys.argv[11]
worker_py = sys.argv[12]
master = hosts[0]

def hcmd(h, argv):
    return argv if h == master else ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', 'root@' + h, shlex.join(argv)]

def ccmd(h, argv):
    return hcmd(h, ['docker', 'exec', '-i', cname, *argv])

def find_snap(variant, rev):
    p = subprocess.run(ccmd(master, ['bash', '-c', f'ls -dt {ctr_root}/{variant}/.megamoe-runs/code/{rev}-* 2>/dev/null | grep -v "\\.tar\\.gz$" | head -n 1']),
                       capture_output=True, text=True, timeout=20, check=True)
    snap = p.stdout.strip()
    if not snap:
        raise RuntimeError(f'missing_snap:{variant}:{rev}')
    return snap

all_data = {}
for idx_v, (vname, rev) in enumerate(variants):
    snap = find_snap(vname, rev)
    out_ctr = f'/tmp/megamoe_verify_{vname}_{int(time.time())}'
    w_ctr = f'{out_ctr}/verify_worker.py'
    port = port_base + idx_v * 2
    hccl = hccl_base + idx_v * 1000
    def prep_node(h):
        subprocess.run(ccmd(h, ['bash', '-c', f'mkdir -p {shlex.quote(out_ctr)} && cat > {shlex.quote(w_ctr)}']),
                       input=worker_py, text=True, check=True, timeout=30)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(prep_node, hosts))

    procs = []
    for rk, h in enumerate(hosts):
        cmd = (f'source {env_file} && export MASTER_ADDR={master_data_ip} MASTER_PORT={port} HCCL_IF_BASE_PORT={hccl} '
               f'PYTHONPATH={shlex.quote(snap)}${{PYTHONPATH:+:$PYTHONPATH}} && cd {shlex.quote(snap)} && '
               + shlex.join([py_bin, w_ctr, str(rk), str(len(hosts)), json.dumps(bs_list), str(num_runs), out_ctr]))
        procs.append((rk, h, subprocess.Popen(ccmd(h, ['bash', '-c', cmd]), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)))
    errs = {}
    for rk, h, p in procs:
        out_s, _ = p.communicate(timeout=420)
        if p.returncode != 0:
            errs[h] = (out_s or '').splitlines()[-10:]
    if errs:
        print(json.dumps({'status': 'FAIL', 'variant': vname, 'errs': errs}, ensure_ascii=False))
        sys.exit(0)
    # Collect rank json files from all 8 nodes
    def fetch_node(item):
        rk, h = item
        p = subprocess.run(ccmd(h, ['python3', '-c', f'import glob, json, pathlib; print(json.dumps({{pathlib.Path(f).stem: json.loads(pathlib.Path(f).read_text()) for f in sorted(glob.glob("{out_ctr}/rank*.json"))}}))']),
                           capture_output=True, text=True, check=True, timeout=30)
        return json.loads(p.stdout)
    merged = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for d in pool.map(fetch_node, enumerate(hosts)):
            merged.update(d)
    all_data[vname] = merged

base_d = all_data['base']
cand_d = all_data[variants[1][0]]
summary = {}
for bs in [str(b) for b in bs_list]:
    total, bit_exact, nan_bad, inf_bad, sent_bad, stats_bad = 0, 0, 0, 0, 0, 0
    mismatches = []
    for rk in range(64):
        k = f'rank{rk:04d}'
        br, cr = base_d[k][bs], cand_d[k][bs]
        for b_it, c_it in zip(br, cr):
            total += 1
            if b_it['sha'] == c_it['sha']:
                bit_exact += 1
            elif len(mismatches) < 5:
                mismatches.append({'rk': rk, 'r': c_it['r'], 'base': b_it['sha'], 'cand': c_it['sha']})
            if c_it['nan'] or b_it['nan']: nan_bad += 1
            if c_it['inf'] or b_it['inf']: inf_bad += 1
            if c_it['sent']: sent_bad += 1
            if not c_it['stats_ok']: stats_bad += 1
    summary[bs] = {'total': total, 'bit_exact': bit_exact, 'nan_bad': nan_bad, 'inf_bad': inf_bad,
                   'sent_bad': sent_bad, 'stats_bad': stats_bad, 'mismatches': mismatches}
ok = all(v['bit_exact'] == v['total'] and v['nan_bad'] == 0 and v['inf_bad'] == 0 and v['sent_bad'] == 0 and v['stats_bad'] == 0 for v in summary.values())
print(json.dumps({'status': 'PASS' if ok else 'FAIL', 'bit_exact_all': ok, 'summary': summary}, ensure_ascii=False))
"""
        wait_start = time.monotonic()
        with ssh_connect_host(hosts[0], user, password, attempts=3) as ctrl:
            while True:
                st = check_all_via_ctrl(ctrl, hosts, False)
                busy = {h: v for h, v in st["nodes"].items() if v.get("busy")}
                if not busy:
                    time.sleep(8)
                    st = check_all_via_ctrl(ctrl, hosts, False)
                    busy = {h: v for h, v in st["nodes"].items() if v.get("busy")}
                if not busy:
                    break
                if time.monotonic() - wait_start >= wait_idle_s:
                    print(json.dumps({"status": "BUSY", "npu_work_started": False, "nodes": busy}, ensure_ascii=False))
                    return 0
                time.sleep(poll_interval_s)
            cmd = shlex.join([
                "python3", "-c", ctrl_verify_py,
                json.dumps(hosts), MASTER_DATA_IP, json.dumps(bs_list), str(num_runs),
                str(port_base), str(hccl_base), json.dumps([["base", base_commit], [cand_variant, cand_commit]]),
                CTR_WORK_ROOT, ENV_FILE, PYTHON_BIN, CONTAINER_NAME, worker_py,
            ])
            stdin, out, err = ctrl.exec_command(cmd, timeout=900)
            stdin.close()
            raw = out.read(65536).decode("utf-8", "replace").strip()
            rc = out.channel.recv_exit_status()
            if raw:
                print(re.sub(r"[<>|&$`]", " ", raw)[:32000])
            else:
                et = err.read(2048).decode("utf-8", "replace").strip()
                print(json.dumps({"status": "FAIL", "rc": rc, "err": et[-500:]}, ensure_ascii=False))
        return 0

    if action == "forensic_1024":
        v7_t1 = options["v7_t1"]
        base_t1 = options["base_t1"]
        v7_t0 = options["v7_t0"]
        base_t0 = options["base_t0"]
        with ssh_connect_host(hosts[0], user, password, attempts=3) as ctrl:
            script = (
                "import csv, json, pathlib, statistics, sys\n"
                "v7_t1, base_t1, v7_t0, base_t0 = [pathlib.Path(x) for x in sys.argv[1:5]]\n"
                "def inspect_t1(root):\n"
                "    ranks = []\n"
                "    for rk in range(64):\n"
                "        d = root / f'node{rk//8:02d}' / 'case003_bs1024_shared1'\n"
                "        cf, jf = d / f'rank{rk:04d}_timer.csv', d / f'rank{rk:04d}_timer.json'\n"
                "        meta = json.loads(jf.read_text()).get('metadata', {})\n"
                "        cpus = float(meta.get('cycles_per_us', 50.0))\n"
                "        ca = meta.get('clock_alignment') or {}\n"
                "        off, orig = float(ca.get('offset_cycles', 0.0)), float(meta.get('origin_cycle', 0.0))\n"
                "        fb = {}\n"
                "        red_cnt = 0\n"
                "        aiv0_poll_e, aiv1_poll_e = 0.0, 0.0\n"
                "        aiv0_red_e, aiv1_red_e = 0.0, 0.0\n"
                "        with cf.open(newline='') as f:\n"
                "            for r in csv.DictReader(f):\n"
                "                fam = r['family']\n"
                "                sc = (float(r['start_cycle']) + off - orig) / cpus\n"
                "                ec = (float(r['end_cycle']) + off - orig) / cpus\n"
                "                if fam not in fb: fb[fam] = [sc, ec]\n"
                "                else:\n"
                "                    if sc < fb[fam][0]: fb[fam][0] = sc\n"
                "                    if ec > fb[fam][1]: fb[fam][1] = ec\n"
                "                if fam == 'AIV_REDUCE_ISSUE':\n"
                "                    red_cnt += 1\n"
                "                    if r['lane'] == 'AIV0': aiv0_red_e = max(aiv0_red_e, ec)\n"
                "                    else: aiv1_red_e = max(aiv1_red_e, ec)\n"
                "                elif fam == 'AIV_FINAL_REDUCE_POLL':\n"
                "                    if r['lane'] == 'AIV0': aiv0_poll_e = max(aiv0_poll_e, ec)\n"
                "                    else: aiv1_poll_e = max(aiv1_poll_e, ec)\n"
                "        ranks.append({'rk': rk, 'nd': rk//8, 'k0': fb['KERNEL_TIMING'][0], 'ke': fb['KERNEL_TIMING'][1],\n"
                "                      'ce': fb['AIV_COMBINE_ISSUE'][1], 'se': fb['AIV_SHARED_GMM2_WAIT'][1],\n"
                "                      'rs': fb['AIV_REDUCE_ISSUE'][0], 're': fb['AIV_REDUCE_ISSUE'][1],\n"
                "                      'pe': fb['AIV_FINAL_REDUCE_POLL'][1], 'red_cnt': red_cnt,\n"
                "                      'v0_pe': aiv0_poll_e, 'v1_pe': aiv1_poll_e, 'v0_re': aiv0_red_e, 'v1_re': aiv1_red_e})\n"
                "    g0 = min(r['k0'] for r in ranks)\n"
                "    for r in ranks:\n"
                "        for k in ('k0','ke','ce','se','rs','re','pe','v0_pe','v1_pe','v0_re','v1_re'):\n"
                "            r[k] = round(r[k] - g0, 1)\n"
                "    by_ke = sorted(ranks, key=lambda x: x['ke'])\n"
                "    by_ce = sorted(ranks, key=lambda x: x['ce'])\n"
                "    red_cnts = [r['red_cnt'] for r in ranks]\n"
                "    return {'slowest6_ke': by_ke[-6:], 'fastest3_ke': by_ke[:3], 'slowest5_ce': [(r['rk'], r['nd'], r['ce'], r['ke']) for r in by_ce[-5:]],\n"
                "            'red_cnt_min_p50_max': [min(red_cnts), sorted(red_cnts)[32], max(red_cnts)]}\n"
                "def inspect_t0(root):\n"
                "    per_rk = []\n"
                "    for rk in range(64):\n"
                "        cp = root / f'node{rk//8:02d}' / 'case003_bs1024_shared1' / f'rank{rk:04d}_msprof.csv'\n"
                "        with cp.open(newline='') as f:\n"
                "            durs = [float(r['duration_us']) for r in csv.DictReader(f)]\n"
                "        per_rk.append((round(statistics.median(durs), 1), round(max(durs), 1), rk, rk//8))\n"
                "    per_rk.sort()\n"
                "    return {'fastest5_rk_p50': per_rk[:5], 'slowest8_rk_p50': per_rk[-8:]}\n"
                "print(json.dumps({'v7_t1': inspect_t1(v7_t1), 'base_t1': inspect_t1(base_t1), 'v7_t0': inspect_t0(v7_t0), 'base_t0': inspect_t0(base_t0)}, ensure_ascii=False))\n"
            )
            cmd = shlex.join(["python3", "-c", script, v7_t1, base_t1, v7_t0, base_t0])
            stdin, out, err = ctrl.exec_command(cmd, timeout=90)
            stdin.close()
            raw = out.read(65536).decode("utf-8", "replace").strip()
            rc = out.channel.recv_exit_status()
            if rc != 0 or not raw:
                et = err.read(2048).decode("utf-8", "replace").strip()
                print(json.dumps({"status": "FAIL", "rc": rc, "err": et[-500:]}, ensure_ascii=False))
                return 0
            print(re.sub(r"[<>|&$`]", " ", raw)[:32000])
        return 0

    if action == "analyze_ab":
        t1_dirs = options["t1_dirs"]
        t0_dirs = options.get("t0_dirs") or {}
        with ssh_connect_host(hosts[0], user, password, attempts=3) as ctrl:
            script = (
                "import csv, json, pathlib, statistics, sys\n"
                "t1_dirs = json.loads(sys.argv[1])\n"
                "t0_dirs = json.loads(sys.argv[2])\n"
                "fams_wanted = ['KERNEL_TIMING','AIV_METADATA','AIV_DISPATCH_ISSUE','AIV_DISPATCH_WAIT','AIC_SHARED_GMM1_ISSUE','AIC_GMM1_ISSUE','AIC_GMM2_ISSUE','AIC_SHARED_GMM2_ISSUE','AIV_SHARED_GMM2_WAIT','AIV_COMBINE_ISSUE','AIV_COMBINE_WAIT','AIV_FINAL_REDUCE_POLL','AIV_REDUCE_ISSUE','AIV_FINAL_CROSS_RANK_WAIT','AIV_OUTPUT_SYNC','AIC_END_SYNC']\n"
                "out = {'t1': {}, 't0': {}}\n"
                "for label, d in t1_dirs.items():\n"
                "    p = pathlib.Path(d)\n"
                "    out['t1'][label] = {}\n"
                "    for cidx, bs in ((1, 256), (2, 512), (3, 1024)):\n"
                "        per_rank = []\n"
                "        for rk in range(64):\n"
                "            tdir = p / f'node{rk//8:02d}' / f'case{cidx:03d}_bs{bs}_shared1'\n"
                "            cf, jf = tdir / f'rank{rk:04d}_timer.csv', tdir / f'rank{rk:04d}_timer.json'\n"
                "            if not (cf.is_file() and jf.is_file()): continue\n"
                "            meta = json.loads(jf.read_text()).get('metadata', {})\n"
                "            cpus = float(meta.get('cycles_per_us', 50.0))\n"
                "            ca = meta.get('clock_alignment') or {}\n"
                "            off, orig = float(ca.get('offset_cycles', 0.0)), float(meta.get('origin_cycle', 0.0))\n"
                "            fb, fsum = {}, {}\n"
                "            with cf.open(newline='') as f:\n"
                "                for r in csv.DictReader(f):\n"
                "                    fam = r['family']\n"
                "                    if fam not in fams_wanted: continue\n"
                "                    sc = (float(r['start_cycle']) + off - orig) / cpus\n"
                "                    ec = (float(r['end_cycle']) + off - orig) / cpus\n"
                "                    if fam not in fb: fb[fam] = [sc, ec]\n"
                "                    else:\n"
                "                        if sc < fb[fam][0]: fb[fam][0] = sc\n"
                "                        if ec > fb[fam][1]: fb[fam][1] = ec\n"
                "                    k = (fam, r['core'], r['lane'])\n"
                "                    fsum[k] = fsum.get(k, 0.0) + max(0.0, ec - sc)\n"
                "            rk_d = {'rk': rk}\n"
                "            for fam, (st, en) in fb.items():\n"
                "                mx = max((v for (f2, _, _), v in fsum.items() if f2 == fam), default=0.0)\n"
                "                rk_d[fam] = (round(st, 2), round(en, 2), round(mx, 2))\n"
                "            per_rank.append(rk_d)\n"
                "        if not per_rank: continue\n"
                "        g0 = min(r['KERNEL_TIMING'][0] for r in per_rank if 'KERNEL_TIMING' in r)\n"
                "        agg = {'n': len(per_rank)}\n"
                "        for fam in fams_wanted:\n"
                "            vals = [r[fam] for r in per_rank if fam in r]\n"
                "            if not vals: continue\n"
                "            ss = sorted(v[0] - g0 for v in vals)\n"
                "            es = sorted(v[1] - g0 for v in vals)\n"
                "            mxs = sorted(v[2] for v in vals)\n"
                "            durs = sorted(v[1] - v[0] for v in vals)\n"
                "            agg[fam] = {'s_min': round(ss[0],1), 's_p50': round(ss[len(ss)//2],1), 's_max': round(ss[-1],1),\n"
                "                        'e_p50': round(es[len(es)//2],1), 'e_max': round(es[-1],1),\n"
                "                        'sp_p50': round(durs[len(durs)//2],1), 'mx_p50': round(mxs[len(mxs)//2],1), 'mx_max': round(mxs[-1],1)}\n"
                "        # Also compute global end minus global combine_issue_end and global shared_gmm2_end\n"
                "        ke_max = agg['KERNEL_TIMING']['e_max']\n"
                "        ce_max = agg['AIV_COMBINE_ISSUE']['e_max']\n"
                "        se_max = agg['AIV_SHARED_GMM2_WAIT']['e_max']\n"
                "        re_max = agg['AIV_FINAL_REDUCE_POLL']['e_max']\n"
                "        agg['_summary'] = {'global_span': round(ke_max, 2), 'launch_skew': round(agg['KERNEL_TIMING']['s_max'] - agg['KERNEL_TIMING']['s_min'], 2),\n"
                "                           'tail_after_comb_max': round(re_max - ce_max, 2), 'tail_after_all_prod': round(re_max - max(ce_max, se_max), 2),\n"
                "                           'comb_e_max': ce_max, 'sh2_e_max': se_max, 'red_e_max': re_max}\n"
                "        out['t1'][label][str(bs)] = agg\n"
                "for label, d in t0_dirs.items():\n"
                "    p = pathlib.Path(d)\n"
                "    out['t0'][label] = {}\n"
                "    for cidx, bs in ((1, 256), (2, 512), (3, 1024)):\n"
                "        by_iter = [[] for _ in range(30)]\n"
                "        for rk in range(64):\n"
                "            cp = p / f'node{rk//8:02d}' / f'case{cidx:03d}_bs{bs}_shared1' / f'rank{rk:04d}_msprof.csv'\n"
                "            if not cp.is_file(): continue\n"
                "            with cp.open(newline='') as f:\n"
                "                durs = [float(r['duration_us']) for r in csv.DictReader(f)]\n"
                "            if len(durs) == 30:\n"
                "                for i, v in enumerate(durs): by_iter[i].append(v)\n"
                "        maxs = [round(max(vs), 1) for vs in by_iter if vs]\n"
                "        p50s = [round(statistics.median(vs), 1) for vs in by_iter if vs]\n"
                "        spreads = [round(max(vs) - min(vs), 1) for vs in by_iter if vs]\n"
                "        out['t0'][label][str(bs)] = {'iter_max_first5': maxs[:5], 'iter_max_last5': maxs[-5:],\n"
                "            'p50_of_rank_p50': round(statistics.median(p50s), 2), 'p50_of_rank_max': round(statistics.median(maxs), 2),\n"
                "            'p50_spread': round(statistics.median(spreads), 2)}\n"
                "print(json.dumps(out, ensure_ascii=False))\n"
            )
            cmd = shlex.join(["python3", "-c", script, json.dumps(t1_dirs), json.dumps(t0_dirs)])
            stdin, out, err = ctrl.exec_command(cmd, timeout=90)
            stdin.close()
            raw = out.read(65536).decode("utf-8", "replace").strip()
            rc = out.channel.recv_exit_status()
            if rc != 0 or not raw:
                et = err.read(2048).decode("utf-8", "replace").strip()
                print(json.dumps({"status": "FAIL", "rc": rc, "err": et[-500:]}, ensure_ascii=False))
                return 0
            print(re.sub(r"[<>|&$`]", " ", raw)[:32000])
        return 0

    if action == "diag_node07":
        with ssh_connect_host(hosts[0], user, password, attempts=3) as ctrl:
            script = (
                "import json, re, shlex, subprocess, sys\n"
                "hosts = [json.loads(sys.argv[1])[0], json.loads(sys.argv[1])[7]]\n"
                "master = hosts[0]\n"
                "def hcmd(h, argv):\n"
                "    return argv if h == master else ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', 'root@' + h, shlex.join(argv)]\n"
                "def one(h):\n"
                "    c1 = 'uptime; uname -r; cat /etc/os-release | head -n 2; npu-smi info -l | head -n 4'\n"
                "    c2 = 'source /opt/deepgemm-ep64/etc/worker-env.sh && sha256sum /usr/local/python3.12.16/lib/python3.12/site-packages/torch_npu/lib/libtorch_npu.so /usr/local/Ascend/cann/lib64/libascendcl.so 2>&1; head -n 20 /opt/deepgemm-ep64/etc/worker-env.sh; lscpu | grep -iE \"Model name|Flags|Architecture\" | head -n 3'\n"
                "    p1 = subprocess.run(hcmd(h, ['bash', '-c', c1]), capture_output=True, text=True, timeout=20)\n"
                "    p2 = subprocess.run(hcmd(h, ['docker', 'exec', '-i', 'deepep_test', 'bash', '-c', c2]), capture_output=True, text=True, timeout=20)\n"
                "    cl = lambda s: [re.sub(r'[<>|&$`\"\\'\\r\\t]+', ' ', l).strip()[:160] for l in s.splitlines() if l.strip()]\n"
                "    return h, {'host': cl(p1.stdout + '\\n' + p1.stderr)[:8], 'ctr': cl(p2.stdout + '\\n' + p2.stderr)[:18]}\n"
                "print(json.dumps(dict(map(one, hosts)), ensure_ascii=False))\n"
            )
            cmd = shlex.join(["python3", "-c", script, json.dumps(hosts)])
            stdin, out, err = ctrl.exec_command(cmd, timeout=45)
            stdin.close()
            raw = out.read(32000).decode("utf-8", "replace").strip()
            print(re.sub(r"[<>|&$`]", " ", raw)[:32000])
        return 0

    if action == "check_import_all":
        start_ctr = bool(options.get("start_containers", False))
        with ssh_connect_host(hosts[0], user, password, attempts=3) as ctrl:
            idle_st = check_all_via_ctrl(ctrl, hosts, start_ctr)
            script = (
                "import concurrent.futures, json, re, shlex, subprocess, sys\n"
                "hosts = json.loads(sys.argv[1])\n"
                "master = hosts[0]\n"
                "def hcmd(h, argv):\n"
                "    return argv if h == master else ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', 'root@' + h, shlex.join(argv)]\n"
                "chk = 'source /opt/deepgemm-ep64/etc/worker-env.sh && /usr/local/python3.12.16/bin/python3 -c \"import torch, torch_npu; print(torch.__version__, torch_npu.__version__)\"; rc=$?; echo RC=$rc; stat -c \"%y %s %n\" /usr/local/python3.12.16/lib/python3.12/site-packages/torch_npu/_C*.so 2>/dev/null; ls -ld /usr/local/Ascend/cann* /usr/local/Ascend/ascend-toolkit/latest 2>/dev/null | head -n 4'\n"
                "def one(h):\n"
                "    p = subprocess.run(hcmd(h, ['docker', 'exec', '-i', 'deepep_test', 'bash', '-c', chk]), capture_output=True, text=True, timeout=30)\n"
                "    lines = [re.sub(r'[<>|&$`\"\\'\\r\\t]+', ' ', l).strip()[:160] for l in (p.stdout + '\\n' + p.stderr).splitlines() if l.strip()]\n"
                "    return h, lines[-8:]\n"
                "with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:\n"
                "    res = dict(pool.map(one, hosts))\n"
                "print(json.dumps(res, ensure_ascii=False))\n"
            )
            cmd = shlex.join(["python3", "-c", script, json.dumps(hosts)])
            stdin, out, err = ctrl.exec_command(cmd, timeout=45)
            stdin.close()
            raw = out.read(32000).decode("utf-8", "replace").strip()
            out_obj = {"all_idle": idle_st.get("all_idle"), "nodes_status": idle_st.get("nodes"), "imports": json.loads(raw) if raw else {}}
            print(re.sub(r"[<>|&$`]", " ", json.dumps(out_obj, ensure_ascii=False))[:32000])
        return 0

    if action == "list_results":
        with ssh_connect_host(hosts[0], user, password, attempts=3) as ctrl:
            script = (
                "import csv, json, pathlib\n"
                "root = pathlib.Path('/var/tmp/megamoe_v43_bundle_d6ecda16/results')\n"
                "rows = []\n"
                "for p in sorted(root.rglob('rank_max_percentiles.csv')):\n"
                "    rel = str(p.relative_to(root))\n"
                "    with p.open() as f:\n"
                "        data = [{k: v for k, v in r.items() if k in ('tokens_per_rank','ranks','iterations','p50_us','p95_us','p99_us','mean_us')} for r in csv.DictReader(f)]\n"
                "    rows.append({'path': rel, 'rows': data})\n"
                "print(json.dumps({'count': len(rows), 'runs': rows[-25:]}, ensure_ascii=False))\n"
            )
            cmd = shlex.join(["python3", "-c", script])
            stdin, out, err = ctrl.exec_command(cmd, timeout=30)
            stdin.close()
            raw = out.read(32000).decode("utf-8", "replace").strip()
            print(re.sub(r"[<>|&$`]", " ", raw)[:32000])
        return 0

    if action == "read_log":
        log_path = options["log_path"]
        tail_n = int(options.get("tail_n", 80))
        with ssh_connect_host(hosts[0], user, password, attempts=3) as ctrl:
            script = (
                "import json, pathlib, re, sys\n"
                "p = pathlib.Path(sys.argv[1])\n"
                "n = int(sys.argv[2])\n"
                "ls = p.read_text(errors='replace').splitlines() if p.is_file() else []\n"
                "out = [re.sub(r'[<>|&$`\"\\'\\r\\t]+', ' ', l).strip()[:220] for l in ls[-n:] if l.strip()]\n"
                "print(json.dumps({'exists': p.is_file(), 'total_lines': len(ls), 'tail': out}, ensure_ascii=False))\n"
            )
            cmd = shlex.join(["python3", "-c", script, log_path, str(tail_n)])
            stdin, out, err = ctrl.exec_command(cmd, timeout=30)
            stdin.close()
            raw = out.read(32000).decode("utf-8", "replace").strip()
            print(re.sub(r"[<>|&$`]", " ", raw)[:32000])
        return 0

    if action == "check_idle":
        with ssh_connect_host(hosts[0], user, password, attempts=3) as ctrl:
            res = check_all_via_ctrl(ctrl, hosts, False)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    if action == "prepare":
        revisions = options["revisions"]
        bundle_name = options.get("bundle_name", "main-7c68845.bundle")
        with ssh_connect_host(hosts[0], user, password, attempts=3) as ctrl:
            st = check_all_via_ctrl(ctrl, hosts, True)
            not_running = {h: v for h, v in st["nodes"].items() if v.get("container") != "running"}
            if not_running:
                print(json.dumps({"status": "FAIL", "stage": "start_containers", "not_running": not_running}, ensure_ascii=False))
                return 0
            cmd = shlex.join([
                "python3", "-c", PREPARE_CTRL_PY,
                json.dumps(hosts), STAGED_SRC, bundle_name, json.dumps(revisions),
                CTR_WORK_ROOT, ENV_FILE, PYTHON_BIN, CONTAINER_NAME,
            ])
            stdin, out, err = ctrl.exec_command(cmd, timeout=900)
            stdin.close()
            raw = out.read(16000).decode("utf-8", "replace").strip()
            rc = out.channel.recv_exit_status()
            if rc != 0 or not raw:
                et = err.read(2048).decode("utf-8", "replace").strip()
                print(json.dumps({"status": "FAIL", "rc": rc, "out": raw[-500:], "err": et[-500:]}, ensure_ascii=False))
                return 0
            print(re.sub(r"[<>|&$`]", " ", raw)[:16000])
        return 0

    if action == "run_sequence":
        jobs = list(options["jobs"])
        wait_idle_s = int(options.get("wait_idle_s", 3600))
        poll_interval_s = int(options.get("poll_interval_s", 25))
        master_data_ip = options.get("master_data_ip", MASTER_DATA_IP)

        wait_start = time.monotonic()
        waited_s = 0.0
        ctrl = ssh_connect_host(hosts[0], user, password, attempts=3)
        try:
            while True:
                busy = None
                try:
                    st = check_all_via_ctrl(ctrl, hosts, False)
                    busy = {h: v for h, v in st["nodes"].items() if v.get("busy")}
                    if not busy and wait_idle_s > 0:
                        time.sleep(10)
                        st = check_all_via_ctrl(ctrl, hosts, False)
                        busy = {h: v for h, v in st["nodes"].items() if v.get("busy")}
                    if not busy:
                        st = check_all_via_ctrl(ctrl, hosts, True)
                        bad = {h: v for h, v in st["nodes"].items() if v.get("busy") or v.get("container") != "running"}
                        if bad:
                            busy = bad
                except Exception:
                    waited_s = round(time.monotonic() - wait_start, 1)
                    if waited_s >= wait_idle_s:
                        raise
                    try:
                        ctrl.close()
                    except Exception:
                        pass
                    time.sleep(min(poll_interval_s, max(5, wait_idle_s - int(waited_s))))
                    ctrl = ssh_connect_host(hosts[0], user, password, attempts=3)
                    continue

                if not busy:
                    results = []
                    for jidx, job in enumerate(jobs):
                        if jidx > 0:
                            time.sleep(5)
                            st_mid = check_all_via_ctrl(ctrl, hosts, False)
                            busy_mid = {h: v for h, v in st_mid["nodes"].items() if v.get("busy")}
                            if busy_mid:
                                results.append({"job_idx": jidx, "status": "BUSY", "npu_work_started": False, "nodes": busy_mid})
                                break
                        j_variant = job["variant"]
                        j_rev = job["expected_commit"]
                        j_timer = int(job.get("timer", 0))
                        j_bs = list(job.get("bs", [32, 64, 128, 256, 512, 1024]))
                        j_policy = job.get("combine_policy", "auto")
                        j_routing = job.get("routing", "balanced")
                        j_tag = job.get("run_tag", f"{j_variant}-t{j_timer}")
                        j_timeout = int(job.get("timeout_s", 1000))
                        j_port = int(job.get("port", 28401 + 2 * jidx))
                        j_verify = bool(job.get("verify_accuracy", False))
                        j_env = job.get("extra_env") or {}
                        cmd = shlex.join([
                            "python3", "-c", RUN_CTRL_PY,
                            json.dumps(hosts), master_data_ip, j_variant, j_rev, str(j_timer),
                            json.dumps(j_bs), j_policy, j_routing, j_tag, str(j_timeout), str(j_port),
                            CTR_WORK_ROOT, ENV_FILE, PYTHON_BIN, CONTAINER_NAME, f"{HANDOVER_DIR}/results",
                            "1" if j_verify else "0",
                            json.dumps(j_env),
                        ])
                        stdin, out, err = ctrl.exec_command(cmd, timeout=j_timeout + 180)
                        stdin.close()
                        raw = out.read(65536).decode("utf-8", "replace").strip()
                        rc = out.channel.recv_exit_status()
                        if raw:
                            last_line = raw.splitlines()[-1].strip()
                            try:
                                parsed = json.loads(last_line)
                            except Exception:
                                parsed = {"status": "FAIL", "rc": rc, "raw_tail": last_line[-500:]}
                        else:
                            et = err.read(2048).decode("utf-8", "replace").strip()
                            parsed = {"status": "FAIL", "rc": rc, "err": et[-500:]}
                        if jidx == 0 and isinstance(parsed, dict) and parsed.get("status") == "BUSY" and parsed.get("npu_work_started") is False:
                            waited_s = round(time.monotonic() - wait_start, 1)
                            if waited_s < wait_idle_s:
                                results = None
                                time.sleep(min(poll_interval_s, max(1, wait_idle_s - int(waited_s))))
                                break
                        results.append(parsed)
                        if not isinstance(parsed, dict) or parsed.get("status") != "PASS":
                            break
                    if results is None:
                        continue
                    overall = "PASS" if (len(results) == len(jobs) and all(isinstance(r, dict) and r.get("status") == "PASS" for r in results)) else "PARTIAL"
                    payload = json.dumps({"status": overall, "waited_s": round(time.monotonic() - wait_start, 1), "results": results}, ensure_ascii=False)
                    print(re.sub(r"[<>|&$`]", " ", payload)[:32000])
                    return 0

                waited_s = round(time.monotonic() - wait_start, 1)
                if waited_s >= wait_idle_s:
                    print(json.dumps({"status": "BUSY", "npu_work_started": False, "waited_s": waited_s, "nodes": busy}, ensure_ascii=False))
                    return 0
                time.sleep(min(poll_interval_s, max(1, wait_idle_s - int(waited_s))))
        finally:
            try:
                ctrl.close()
            except Exception:
                pass
        return 0

    if action == "run":
        variant = options["variant"]
        revision = options["expected_commit"]
        timer_mode = int(options.get("timer", 0))
        bs_list = list(options.get("bs", [32, 64, 128, 256, 512, 1024]))
        combine_policy = options.get("combine_policy", "auto")
        routing = options.get("routing", "balanced")
        run_tag = options.get("run_tag", f"{variant}-t{timer_mode}")
        timeout_s = int(options.get("timeout_s", 1000))
        port = int(options.get("port", 28361))
        master_data_ip = options.get("master_data_ip", MASTER_DATA_IP)
        verify_accuracy = bool(options.get("verify_accuracy", False))
        extra_env = options.get("extra_env") or {}
        wait_idle_s = int(options.get("wait_idle_s", 0))
        poll_interval_s = int(options.get("poll_interval_s", 25))

        wait_start = time.monotonic()
        waited_s = 0.0
        ctrl = ssh_connect_host(hosts[0], user, password, attempts=3)
        try:
            while True:
                busy = None
                try:
                    st = check_all_via_ctrl(ctrl, hosts, False)
                    busy = {h: v for h, v in st["nodes"].items() if v.get("busy")}
                    if not busy and wait_idle_s > 0:
                        # Always confirm 10s consecutive idle so we never jump into a brief gap between another job's cases.
                        time.sleep(10)
                        st = check_all_via_ctrl(ctrl, hosts, False)
                        busy = {h: v for h, v in st["nodes"].items() if v.get("busy")}
                    if not busy:
                        st = check_all_via_ctrl(ctrl, hosts, True)
                        bad = {h: v for h, v in st["nodes"].items() if v.get("busy") or v.get("container") != "running"}
                        if bad:
                            busy = bad
                except Exception as exc:
                    waited_s = round(time.monotonic() - wait_start, 1)
                    if waited_s >= wait_idle_s:
                        raise
                    try:
                        ctrl.close()
                    except Exception:
                        pass
                    time.sleep(min(poll_interval_s, max(5, wait_idle_s - int(waited_s))))
                    ctrl = ssh_connect_host(hosts[0], user, password, attempts=3)
                    continue

                if not busy:
                    cmd = shlex.join([
                        "python3", "-c", RUN_CTRL_PY,
                        json.dumps(hosts), master_data_ip, variant, revision, str(timer_mode),
                        json.dumps(bs_list), combine_policy, routing, run_tag, str(timeout_s), str(port),
                        CTR_WORK_ROOT, ENV_FILE, PYTHON_BIN, CONTAINER_NAME, f"{HANDOVER_DIR}/results",
                        "1" if verify_accuracy else "0",
                        json.dumps(extra_env),
                    ])
                    stdin, out, err = ctrl.exec_command(cmd, timeout=timeout_s + 180)
                    stdin.close()
                    raw = out.read(65536).decode("utf-8", "replace").strip()
                    rc = out.channel.recv_exit_status()
                    # If another job grabbed the NPUs right at prelaunch check, keep waiting instead of aborting.
                    if raw:
                        last_line = raw.splitlines()[-1].strip()
                        try:
                            parsed = json.loads(last_line)
                        except Exception:
                            parsed = None
                        if isinstance(parsed, dict) and parsed.get("status") == "BUSY" and parsed.get("npu_work_started") is False:
                            waited_s = round(time.monotonic() - wait_start, 1)
                            if waited_s < wait_idle_s:
                                time.sleep(min(poll_interval_s, max(1, wait_idle_s - int(waited_s))))
                                continue
                        print(re.sub(r"[<>|&$`]", " ", raw)[:32000])
                    else:
                        et = err.read(2048).decode("utf-8", "replace").strip()
                        print(json.dumps({"status": "FAIL", "rc": rc, "err": et[-500:]}, ensure_ascii=False))
                    return 0

                waited_s = round(time.monotonic() - wait_start, 1)
                if waited_s >= wait_idle_s:
                    print(json.dumps({"status": "BUSY", "npu_work_started": False, "waited_s": waited_s, "nodes": busy}, ensure_ascii=False))
                    return 0
                time.sleep(min(poll_interval_s, max(1, wait_idle_s - int(waited_s))))
        finally:
            try:
                ctrl.close()
            except Exception:
                pass
        return 0

    raise ValueError(f"unsupported_action:{action}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "err": type(exc).__name__, "msg": re.sub(r"[<>|&$`'\"]", " ", str(exc))[:300]}))
        raise SystemExit(0)
