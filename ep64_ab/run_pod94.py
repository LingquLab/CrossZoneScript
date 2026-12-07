#!/usr/bin/env python3
"""Setup and run EP64 MegaMoE A/B benchmarks on the 141.61.94.x Pod using pt_lm_arm_210:hccl_ofi + /mnt/share."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import logging
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time

from ssh_util import load_pod_credentials, ssh_connect

CONTAINER_NAME = "megamoe_ep64_bench"
LEGACY_CONTAINER_NAME = "dhp_megamoe_66b9b120"
IMAGE_NAME = "pt_lm_arm_210:hccl_ofi"
REF_CONTAINER = "dsv4pro_128p"
SHARE_ROOT = "/mnt/share/megamoe-ep64-bench"
REPO_DIR = f"{SHARE_ROOT}/DeepGEMM-Ascend-public"
RESULTS_DIR = f"{SHARE_ROOT}/results"
PY_WRAPPER = f"{SHARE_ROOT}/py_in_docker.sh"
HOST_ENV_FILE = f"{SHARE_ROOT}/host_env.sh"
PY_STUBS_DIR = f"{SHARE_ROOT}/py_stubs"

ENSURE_WRAPPER_PY = r"""
import pathlib, sys

share_root = pathlib.Path(sys.argv[1])
py_wrapper = pathlib.Path(sys.argv[2])
host_env_file = pathlib.Path(sys.argv[3])
py_stubs_dir = pathlib.Path(sys.argv[4])
container_name = sys.argv[5]
sysinc = share_root / 'sysinc'

# Fail-fast import-only tilelang stub for deep_gemm/__init__.py (hc_prenorm.py)
# Used only when tilelang is absent in container site-packages; test_mega_moe --skip-baseline does not call tilelang.
tl_dir = py_stubs_dir / 'tilelang'
(tl_dir / 'ascend').mkdir(parents=True, exist_ok=True)
(tl_dir / '__init__.py').write_text('''def jit(fn=None, **kwargs):
    def _wrap(f):
        def _blocked(*a, **kw):
            raise RuntimeError("tilelang stub: tilelang is not installed in container")
        _blocked.compile = _blocked
        return _blocked
    return _wrap(fn) if fn is not None else _wrap
''', encoding='utf-8')
(tl_dir / 'ascend' / '__init__.py').write_text('from . import language\n', encoding='utf-8')
(tl_dir / 'ascend' / 'language.py').write_text('''class dtype:
    def __init__(self, name):
        self.name = name
bfloat16 = dtype("bfloat16")
float32 = dtype("float32")
''', encoding='utf-8')
(tl_dir / 'layout.py').write_text('''def make_ascend_compact_nz_layout(*args, **kwargs):
    raise RuntimeError("tilelang stub: tilelang is not installed in container")
''', encoding='utf-8')

host_env_file.write_text('source /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1 || true\n', encoding='utf-8')
host_env_file.chmod(0o755)

wrapper_body = f'''#!/usr/bin/env bash
set -euo pipefail
env_args=()
for v in PYTHONPATH MASTER_ADDR MASTER_PORT WORLD_SIZE RANK EP_DISABLE_BARRIER_PROFILING \\
         PYTHONDONTWRITEBYTECODE DG_SKIP_BUILD DG_USE_LOCAL_VERSION CC CXX CXXFLAGS CPATH \\
         HCCL_CONNECT_TIMEOUT HCCL_EXEC_TIMEOUT DG_JIT_CACHE_DIR; do
    if [[ -n "${{!v+x}}" ]]; then
        env_args+=(-e "$v")
    fi
done
exec docker exec -w "$PWD" "${{env_args[@]}}" \\
    -e DG_JIT_CACHE_DIR=/tmp/megamoe-ep64-jit-cache \\
    -e HCCL_CONNECT_TIMEOUT=1800 \\
    -e HCCL_EXEC_TIMEOUT=1800 \\
    {container_name} \\
    bash -lc '
        source /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1 || true
        if [[ -d {str(sysinc)} ]]; then
            export CPATH="${{CPATH:+$CPATH:}}{str(sysinc)}"
        fi
        if [[ -d {str(py_stubs_dir)} ]] && [[ ! -d /usr/local/lib/python3.12/site-packages/tilelang ]]; then
            export PYTHONPATH="${{PYTHONPATH:+$PYTHONPATH:}}{str(py_stubs_dir)}"
        fi
        toolchain="${{ASCEND_HOME_PATH:-/usr/local/Ascend/cann}}/tools/hcc/bin/$(uname -m)-target-linux-gnu"
        if [[ -z ${{CXX:-}} && -x "$toolchain-g++" ]] && ! c++ -std=c++20 -E -x c++ - >/dev/null 2>&1 <<< "#include <format>"; then
            export CXX="$toolchain-g++" CC="${{CC:-$toolchain-gcc}}"
            if [[ -f /usr/include/elfutils/libdwfl.h ]]; then
                export CPATH="${{CPATH:+$CPATH:}}/usr/include"
            fi
        fi
        exec python3 "$@"
    ' -- "$@"
'''
py_wrapper.write_text(wrapper_body, encoding='utf-8')
py_wrapper.chmod(0o755)
print('OK')
"""

START_CONTAINER_PY = r"""
import json, subprocess, sys

cname, image, ref_c, share_root = sys.argv[1:5]

# Remove legacy container name if present
subprocess.run(['docker', 'rm', '-f', 'dhp_megamoe_66b9b120'], capture_output=True, text=True, timeout=15)

# Reuse if already running
chk = subprocess.run(['docker', 'inspect', '-f', '{{.State.Running}}', cname], capture_output=True, text=True, timeout=10)
if chk.returncode == 0 and chk.stdout.strip() == 'true':
    print(json.dumps({'status': 'reused', 'container': cname}))
    sys.exit(0)
if chk.returncode == 0:
    subprocess.run(['docker', 'rm', '-f', cname], capture_output=True, text=True, timeout=15)

# Read binds & devices from existing reference container (dsv4pro_128p)
di = subprocess.run(['docker', 'inspect', ref_c], capture_output=True, text=True, timeout=15)
if di.returncode != 0:
    # Fallback minimal Ascend + URMA binds/devices
    binds = [
        '/etc/hccn.conf:/etc/hccn.conf',
        '/usr/local/Ascend:/usr/local/Ascend',
        '/usr/local/sbin:/usr/local/sbin',
        '/usr/local/dcmi:/usr/local/dcmi',
        '/usr/local/bin/npu-smi:/usr/local/bin/npu-smi',
        '/usr/bin/hccn_tool:/usr/bin/hccn_tool',
        '/etc/hixlep:/etc/hixlep',
    ]
    devices = ['/dev/davinci_manager', '/dev/hisi_hdc', '/dev/ummu', '/dev/uburma'] + [f'/dev/davinci{i}' for i in range(8)]
    priv = True
else:
    hc = json.loads(di.stdout)[0]['HostConfig']
    binds = list(hc.get('Binds') or [])
    devices = [d['PathOnHost'] for d in (hc.get('Devices') or [])]
    priv = bool(hc.get('Privileged'))

if not any(b.startswith('/mnt/share:') for b in binds):
    binds.append('/mnt/share:/mnt/share')

cmd = ['docker', 'run', '-d', '--name', cname, '--net=host', '--ipc=host', '--ulimit', 'memlock=-1']
if priv:
    cmd.append('--privileged')
for b in binds:
    cmd += ['-v', b]
for d in devices:
    cmd += ['--device', d]
cmd += ['--entrypoint', 'sleep', image, 'infinity']

p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
if p.returncode != 0:
    print(json.dumps({'status': 'FAIL', 'rc': p.returncode, 'err': (p.stderr or '')[:300]}))
    sys.exit(2)
print(json.dumps({'status': 'started', 'container': cname, 'binds': len(binds), 'devices': len(devices)}))
"""

UNPACK_AND_PREPARE_PY = r"""
import json, os, pathlib, shlex, subprocess, sys, time

share_root = pathlib.Path(sys.argv[1])
repo_dir = pathlib.Path(sys.argv[2])
results_dir = pathlib.Path(sys.argv[3])
py_wrapper = pathlib.Path(sys.argv[4])
revisions = json.loads(sys.argv[5])
container_name = sys.argv[6]

results_dir.mkdir(parents=True, exist_ok=True)
bundles = share_root / 'bundles'
legacy_dir = pathlib.Path('/mnt/share/dhp-66b9b120')
if legacy_dir.exists() and legacy_dir != share_root:
    subprocess.run(['rm', '-rf', str(legacy_dir)], capture_output=True, text=True, timeout=60)

def run(cmd, cwd=None, timeout=600):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        lines = ((p.stdout or '') + '\n' + (p.stderr or '')).splitlines()
        errs = [ln[:180] for ln in lines if any(k in ln.lower() for k in ('error:', 'fatal error', 'no such file', 'failed:', 'undefined reference', 'not found'))]
        print(json.dumps({'status': 'FAIL', 'rc': p.returncode, 'errs': errs[:12]}, ensure_ascii=False))
        sys.exit(2)
    return p.stdout

# 1. Unpack / update main repo from uploaded bundle
if not (repo_dir / '.git').is_dir():
    run(['git', 'clone', str(bundles / 'main.bundle'), str(repo_dir)], timeout=180)
else:
    run(['git', 'fetch', str(bundles / 'main.bundle'), '+refs/heads/*:refs/remotes/bundle/*'], cwd=str(repo_dir), timeout=120)
run(['git', 'fetch', str(bundles / 'main.bundle'), '+refs/heads/*:refs/heads/*'], cwd=str(repo_dir), timeout=120)

# 2. Unpack submodules third-party/deep-jit and third-party/magic_enum from uploaded bundles
for sub, bname in (('third-party/deep-jit', 'deep-jit.bundle'), ('third-party/magic_enum', 'magic_enum.bundle')):
    sub_dir = repo_dir / sub
    bpath = bundles / bname
    if not (sub_dir / '.git').exists():
        if sub_dir.exists():
            run(['rm', '-rf', str(sub_dir)])
        sub_dir.parent.mkdir(parents=True, exist_ok=True)
        run(['git', 'clone', str(bpath), str(sub_dir)], timeout=120)
    else:
        run(['git', 'fetch', str(bpath), '+refs/heads/*:refs/heads/*'], cwd=str(sub_dir), timeout=120)

# 2b. Ensure elfutils headers (libdwfl.h) are available for deep-jit C++ extension build
sysinc = share_root / 'sysinc'
if not (sysinc / 'elfutils' / 'libdwfl.h').is_file():
    sysinc.mkdir(parents=True, exist_ok=True)
    if pathlib.Path('/usr/include/elfutils/libdwfl.h').is_file():
        subprocess.run(['bash', '-lc', f'cp -a /usr/include/elfutils /usr/include/gelf.h /usr/include/libelf.h /usr/include/dwarf.h {shlex.quote(str(sysinc))}/ 2>/dev/null || true'])
    if not (sysinc / 'elfutils' / 'libdwfl.h').is_file():
        for img in (
            'harbor.computing.lab.rnd.huawei.com/hisecr/vllm-ascend:nightly-ci-main-a5-openeuler-cann9.3.0_20261113161300-20261120-r129',
            'harbor.computing.lab.rnd.huawei.com/hisecr/vllm-ascend:nightly-ci-main-a5-cann9.3.0_20261113161300-20261117-r112',
            'ascend-triton:latest',
            'mindspeed-llm-1126:mindspeed-llm-v1',
            'pt_lm_arm_210:autotest',
        ):
            subprocess.run([
                'docker', 'run', '--rm', '-v', f'{sysinc}:/out', '--entrypoint', 'bash', img, '-c',
                'test -f /usr/include/elfutils/libdwfl.h && cp -a /usr/include/elfutils /usr/include/gelf.h /usr/include/libelf.h /usr/include/dwarf.h /out/ 2>/dev/null || true'
            ], capture_output=True, text=True, timeout=30)
            if (sysinc / 'elfutils' / 'libdwfl.h').is_file():
                break
    if not (sysinc / 'elfutils' / 'libdwfl.h').is_file():
        (sysinc / 'elfutils').mkdir(parents=True, exist_ok=True)
        (sysinc / 'elfutils' / 'libdwfl.h').write_text('''#ifndef _ELFUTILS_LIBDWFL_H
#define _ELFUTILS_LIBDWFL_H
#include <stdint.h>
#include <sys/types.h>
#ifdef __cplusplus
extern "C" {
#endif
typedef struct Dwfl Dwfl;
typedef struct Dwfl_Module Dwfl_Module;
typedef struct Dwfl_Line Dwfl_Line;
typedef struct Elf Elf;
typedef uint64_t Dwarf_Addr;
typedef uint64_t Dwarf_Word;
typedef uint64_t GElf_Addr;
typedef uint32_t GElf_Word;
typedef struct {
    int (*find_elf)(Dwfl_Module *mod, void **userdata, const char *modname,
                    Dwarf_Addr base, char **file_name, Elf **elfp);
    int (*find_debuginfo)(Dwfl_Module *mod, void **userdata, const char *modname,
                          Dwarf_Addr base, const char *file_name, const char *debuglink_file,
                          GElf_Word debuglink_crc, char **debuginfo_file_name);
    int (*section_address)(Dwfl_Module *mod, void **userdata, const char *modname,
                           Dwarf_Addr base, const char *secname, GElf_Word shndx,
                           const void *shdr, Dwarf_Addr *addr);
    char **debuginfo_path;
} Dwfl_Callbacks;
extern Dwfl *dwfl_begin(const Dwfl_Callbacks *callbacks);
extern int dwfl_linux_proc_report(Dwfl *dwfl, pid_t pid);
extern int dwfl_report_end(Dwfl *dwfl, int (*removed)(Dwfl_Module *, void *, const char *, Dwarf_Addr, void *), void *arg);
extern Dwfl_Module *dwfl_addrmodule(Dwfl *dwfl, Dwarf_Addr address);
extern const char *dwfl_module_addrname(Dwfl_Module *mod, GElf_Addr address);
extern Dwfl_Line *dwfl_module_getsrc(Dwfl_Module *mod, Dwarf_Addr addr);
extern const char *dwfl_lineinfo(const Dwfl_Line *line, Dwarf_Addr *addr, int *linep, int *colp, Dwarf_Word *mtime, Dwarf_Word *length);
extern int dwfl_linux_proc_find_elf(Dwfl_Module *mod, void **userdata, const char *modname, Dwarf_Addr base, char **file_name, Elf **elfp);
#ifdef __cplusplus
}
#endif
#endif
''', encoding='utf-8')

# 3. Write py_in_docker.sh wrapper (accessible on all 8 nodes via /mnt/share)
wrapper_body = f'''#!/usr/bin/env bash
set -euo pipefail
env_args=()
for v in PYTHONPATH MASTER_ADDR MASTER_PORT WORLD_SIZE RANK EP_DISABLE_BARRIER_PROFILING \\
         PYTHONDONTWRITEBYTECODE DG_SKIP_BUILD DG_USE_LOCAL_VERSION CC CXX CXXFLAGS CPATH \\
         HCCL_CONNECT_TIMEOUT HCCL_EXEC_TIMEOUT DG_JIT_CACHE_DIR; do
    if [[ -n "${{!v+x}}" ]]; then
        env_args+=(-e "$v")
    fi
done
exec docker exec -w "$PWD" "${{env_args[@]}}" \\
    -e DG_JIT_CACHE_DIR=/tmp/megamoe-ep64-jit-cache \\
    -e HCCL_CONNECT_TIMEOUT=1800 \\
    -e HCCL_EXEC_TIMEOUT=1800 \\
    {container_name} \\
    bash -lc '
        source /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1 || true
        if [[ -d {str(sysinc)} ]]; then
            export CPATH="${{CPATH:+$CPATH:}}{str(sysinc)}"
        fi
        toolchain="${{ASCEND_HOME_PATH:-/usr/local/Ascend/cann}}/tools/hcc/bin/$(uname -m)-target-linux-gnu"
        if [[ -z ${{CXX:-}} && -x "$toolchain-g++" ]] && ! c++ -std=c++20 -E -x c++ - >/dev/null 2>&1 <<< "#include <format>"; then
            export CXX="$toolchain-g++" CC="${{CC:-$toolchain-gcc}}"
            if [[ -f /usr/include/elfutils/libdwfl.h ]]; then
                export CPATH="${{CPATH:+$CPATH:}}/usr/include"
            fi
        fi
        exec python3 "$@"
    ' -- "$@"
'''
py_wrapper.write_text(wrapper_body, encoding='utf-8')
py_wrapper.chmod(0o755)

# 4. Pre-package requested revisions on node 0 (CPU-only, writes into NFS cache)
cache_dir = repo_dir / '.megamoe-runs' / 'code'
cache_dir.mkdir(parents=True, exist_ok=True)
prepared = []
for branch, expected in revisions.items():
    run(['git', 'checkout', '-f', expected], cwd=str(repo_dir), timeout=60)
    actual = run(['git', 'rev-parse', 'HEAD'], cwd=str(repo_dir), timeout=30).strip()
    if actual != expected:
        raise RuntimeError(f'COMMIT_MISMATCH:{actual}!={expected}')
    t0 = time.monotonic()
    pkg_cmd = (
        f'source /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1 || true; '
        + shlex.join(['bash', str(repo_dir / 'scripts/package_megamoe_run.sh'),
                      str(repo_dir), expected, str(py_wrapper), str(cache_dir)])
    )
    out = run(['bash', '-lc', pkg_cmd], cwd=str(repo_dir), timeout=600)
    snap = out.strip().splitlines()[-1]
    prepared.append({'branch': branch, 'commit': actual, 'snapshot': pathlib.Path(snap).name, 'elapsed_s': round(time.monotonic() - t0, 2)})

print(json.dumps({'status': 'PASS', 'prepared': prepared, 'npu_work_started': False}, ensure_ascii=False))
"""

RUN_BENCH_PY = r"""
import csv, json, pathlib, re, shlex, subprocess, sys, time

repo_dir = pathlib.Path(sys.argv[1])
results_dir = pathlib.Path(sys.argv[2])
py_wrapper = sys.argv[3]
hosts = json.loads(sys.argv[4])
branch = sys.argv[5]
expected_commit = sys.argv[6]
timer_mode = int(sys.argv[7])
bs_list = json.loads(sys.argv[8])
combine_policy = sys.argv[9]
routing = sys.argv[10]
run_tag = sys.argv[11]
timeout_s = int(sys.argv[12])
port = int(sys.argv[13])

results_dir.mkdir(parents=True, exist_ok=True)
log_path = results_dir / f'megamoe-ep64-{run_tag}.log'
diag_path = results_dir / f'megamoe-ep64-{run_tag}.diag.json'

# Verify node 0 NPUs idle before starting
for dev in range(8):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)], capture_output=True, text=True, timeout=8)
    if p.returncode != 0 or 'No process in device.' not in p.stdout or re.search(r'Process id\s*:', p.stdout, re.I):
        print(json.dumps({'status': 'BUSY', 'dev': dev, 'npu_work_started': False}))
        sys.exit(2)

# Checkout exact commit
chk = subprocess.run(
    ['bash', '-lc', f'set -euo pipefail; cd {shlex.quote(str(repo_dir))}; git checkout -f {shlex.quote(expected_commit)}; git rev-parse HEAD'],
    capture_output=True, text=True, timeout=60
)
if chk.returncode != 0 or chk.stdout.strip() != expected_commit:
    print(json.dumps({'status': 'FAIL', 'stage': 'checkout', 'err': (chk.stderr or '')[:200]}))
    sys.exit(2)

cmd = [
    'python3', str(repo_dir / 'scripts/run_megamoe_ep64.py'),
    '--hosts', *hosts,
    '--repo', str(repo_dir),
    '--env-file', '/mnt/share/megamoe-ep64-bench/host_env.sh',
    '--python', py_wrapper,
    '--timer', str(timer_mode),
    '--LL', '1',
    '--bs', *[str(b) for b in bs_list],
    '--combine-policy', combine_policy,
    '--routing', routing,
    '--port', str(port),
    '--timeout', str(max(300, timeout_s - 60)),
]

t0 = time.monotonic()
timed_out = False
with log_path.open('wb') as f:
    try:
        p = subprocess.run(cmd, cwd=str(results_dir), stdout=f, stderr=subprocess.STDOUT, timeout=timeout_s)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        rc = 124
        timed_out = True
elapsed = round(time.monotonic() - t0, 2)
log_lines = log_path.read_text(errors='replace').splitlines()

out_dir = None
for ln in log_lines:
    s = ln.strip()
    if s.startswith(str(results_dir) + '/megamoe_ep'):
        out_dir = pathlib.Path(s)
        break

report = {
    'status': 'PASS' if rc == 0 else ('TIMED_OUT' if timed_out else 'FAIL'),
    'rc': rc,
    'branch': branch,
    'commit': expected_commit,
    'timer': timer_mode,
    'bs': bs_list,
    'combine_policy': combine_policy,
    'routing': routing,
    'elapsed_s': elapsed,
    'output_dir': str(out_dir) if out_dir else None,
}

if out_dir and out_dir.is_dir():
    pct_file = out_dir / 'rank_max_percentiles.csv'
    if pct_file.is_file():
        with pct_file.open() as f:
            pct_rows = list(csv.DictReader(f))
        # Also compute per-iteration rank-max mean from the 64 raw rank*_msprof.csv files
        for idx, row in enumerate(pct_rows, 1):
            bs = int(row['tokens_per_rank'])
            maxima = None
            verified = 0
            for rk in range(len(hosts) * 8):
                cpath = out_dir / f'node{rk // 8:02d}' / f'case{idx:03d}_bs{bs}_shared1' / f'rank{rk:04d}_msprof.csv'
                if not cpath.is_file():
                    continue
                with cpath.open(newline='') as cf:
                    durs = [float(r['duration_us']) for r in csv.DictReader(cf)]
                if len(durs) == 30:
                    verified += 1
                    maxima = durs if maxima is None else [max(a, b) for a, b in zip(maxima, durs)]
            if maxima and verified == len(hosts) * 8:
                row['mean_us'] = f'{sum(maxima) / len(maxima):.3f}'
                row['verified_ranks'] = verified
        report['rank_max_percentiles'] = pct_rows
    tsum_file = out_dir / 'timer_summary.json'
    if tsum_file.is_file():
        try:
            tsum = json.loads(tsum_file.read_text(encoding='utf-8'))
            by_case = {}
            for row in tsum:
                tok = str(row.get('tokens_per_rank', ''))
                rk = int(row.get('rank', -1))
                ku = row.get('kernel_us')
                if ku is None:
                    ku = row.get('families', {}).get('KERNEL_TIMING', {}).get('end_us')
                if tok and ku is not None:
                    by_case.setdefault(tok, []).append((float(ku), rk))
            compact_k, compact_s = {}, {}
            bs_order = [int(b) for b in bs_list]
            for tok, vals in sorted(by_case.items(), key=lambda kv: int(kv[0])):
                vals.sort()
                s_us, s_rk = vals[-1]
                compact_k[tok] = {
                    'ranks': len(vals),
                    'min': round(vals[0][0], 2),
                    'p50': round(vals[len(vals) // 2][0], 2),
                    'max': round(s_us, 2),
                    'slowest_rank': s_rk,
                }
                bs_i = int(tok)
                case_idx = (bs_order.index(bs_i) + 1) if bs_i in bs_order else 1
                tdir = out_dir / f'node{s_rk // 8:02d}' / f'case{case_idx:03d}_bs{bs_i}_shared1'
                tcsv = tdir / f'rank{s_rk:04d}_timer.csv'
                tjson = tdir / f'rank{s_rk:04d}_timer.json'
                if tcsv.is_file() and tjson.is_file():
                    meta = json.loads(tjson.read_text(encoding='utf-8')).get('metadata', {})
                    cpus = float(meta.get('cycles_per_us', 50.0))
                    ca = meta.get('clock_alignment') or {}
                    off = float(ca.get('offset_cycles', 0.0))
                    orig = float(meta.get('origin_cycle', 0.0))
                    fam_bounds = {}
                    fam_core_sum = {}
                    with tcsv.open(newline='') as cf:
                        for r in csv.DictReader(cf):
                            fam = r['family']
                            sc = (float(r['start_cycle']) + off - orig) / cpus
                            ec = (float(r['end_cycle']) + off - orig) / cpus
                            dur = max(0.0, ec - sc)
                            if fam not in fam_bounds:
                                fam_bounds[fam] = [sc, ec]
                            else:
                                if sc < fam_bounds[fam][0]:
                                    fam_bounds[fam][0] = sc
                                if ec > fam_bounds[fam][1]:
                                    fam_bounds[fam][1] = ec
                            ck = (fam, r['core'], r['lane'])
                            fam_core_sum[ck] = fam_core_sum.get(ck, 0.0) + dur
                    fams_out = {}
                    for fam, (st, en) in sorted(fam_bounds.items()):
                        mx = max((v for (f2, _, _), v in fam_core_sum.items() if f2 == fam), default=0.0)
                        fams_out[fam] = {'s': round(st, 2), 'e': round(en, 2), 'sp': round(en - st, 2), 'mx': round(mx, 2)}
                    compact_s[tok] = {'rank': s_rk, 'families': fams_out}
            report['timer_kernel_us_by_case'] = compact_k
            report['timer_stage_breakdown'] = compact_s
        except Exception as exc:
            report['timer_parse_error'] = f'{type(exc).__name__}:{str(exc)[:100]}'

if rc != 0:
    # Include brief sanitized error tail
    report['log_tail'] = [re.sub(r'[<>|&$`"\']', ' ', ln)[:160] for ln in log_lines[-12:]]
    if out_dir and out_dir.is_dir():
        nerrs = {}
        for lf in ('package.log', 'node00_import.log', 'node00.log', 'node01.log'):
            p = out_dir / lf
            if p.is_file():
                lines = p.read_text(errors='replace').splitlines()
                nerrs[lf] = [re.sub(r'[<>|&$`"\']', ' ', ln)[:160] for ln in lines[-8:]]
        report['worker_tails'] = nerrs

diag_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
payload = re.sub(r'[<>|&$`]', ' ', json.dumps(report, ensure_ascii=False))
print(payload)
sys.exit(0 if rc == 0 else 2)
"""


def run_local(cmd, cwd=None, timeout=300):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"local_cmd_failed:{cmd[:4]}:{p.returncode}:{(p.stderr or p.stdout)[-200:]}")
    return p.stdout


def build_and_upload_bundles(client, repo_url, upstream_url, revisions):
    cache = Path(tempfile.gettempdir()) / "megamoe-ep64-deepgemm-src"
    if not (cache / ".git").is_dir():
        run_local(["git", "clone", "--recurse-submodules", repo_url, str(cache)], timeout=300)
    else:
        run_local(["git", "remote", "set-url", "origin", repo_url], cwd=str(cache), timeout=30)
    # Add upstream remote if needed
    remotes = run_local(["git", "remote"], cwd=str(cache), timeout=30).splitlines()
    if "upstream" not in remotes:
        run_local(["git", "remote", "add", "upstream", upstream_url], cwd=str(cache), timeout=30)
    else:
        run_local(["git", "remote", "set-url", "upstream", upstream_url], cwd=str(cache), timeout=30)

    run_local(["git", "fetch", "origin", "codex/combine-sentinel-polling"], cwd=str(cache), timeout=180)
    run_local(["git", "fetch", "upstream", "develop/main"], cwd=str(cache), timeout=180)
    for branch, expected in revisions.items():
        run_local(["git", "branch", "-f", branch, expected], cwd=str(cache), timeout=30)
        actual = run_local(["git", "rev-parse", branch], cwd=str(cache), timeout=30).strip()
        if actual != expected:
            raise RuntimeError(f"GREEN_COMMIT_MISMATCH:{branch}:{actual}!={expected}")

    run_local(["git", "submodule", "update", "--init", "--recursive", "third-party/deep-jit", "third-party/magic_enum"], cwd=str(cache), timeout=180)

    bdir = Path(tempfile.gettempdir()) / "megamoe-ep64-bundles"
    bdir.mkdir(parents=True, exist_ok=True)
    main_b = bdir / "main.bundle"
    dj_b = bdir / "deep-jit.bundle"
    me_b = bdir / "magic_enum.bundle"
    run_local(["git", "bundle", "create", str(main_b), *revisions.keys()], cwd=str(cache), timeout=120)
    run_local(["git", "bundle", "create", str(dj_b), "HEAD", "--all"], cwd=str(cache / "third-party/deep-jit"), timeout=120)
    run_local(["git", "bundle", "create", str(me_b), "HEAD", "--all"], cwd=str(cache / "third-party/magic_enum"), timeout=120)

    stdin, out, err = client.exec_command(f"mkdir -p {shlex.quote(SHARE_ROOT + '/bundles')}", timeout=15)
    stdin.close()
    assert out.channel.recv_exit_status() == 0
    sftp = client.open_sftp()
    try:
        for lp in (main_b, dj_b, me_b):
            sftp.put(str(lp), f"{SHARE_ROOT}/bundles/{lp.name}")
    finally:
        sftp.close()
    return {lp.name: lp.stat().st_size for lp in (main_b, dj_b, me_b)}


def start_container_on_node(idx, hosts, user, password):
    time.sleep(0.15 * (idx % 4))
    with ssh_connect(idx, hosts, user, password, attempts=3) as c:
        cmd = shlex.join(["python3", "-c", START_CONTAINER_PY, CONTAINER_NAME, IMAGE_NAME, REF_CONTAINER, SHARE_ROOT])
        stdin, out, err = c.exec_command(cmd, timeout=60)
        stdin.close()
        raw = out.read(2048).decode("utf-8", "replace").strip()
        rc = out.channel.recv_exit_status()
        if rc != 0:
            return hosts[idx], {"status": "FAIL", "rc": rc, "raw": raw[:200]}
        return hosts[idx], json.loads(raw)


def stop_container_on_node(idx, hosts, user, password):
    time.sleep(0.1 * (idx % 4))
    with ssh_connect(idx, hosts, user, password, attempts=3) as c:
        stdin, out, err = c.exec_command(
            f"docker rm -f {shlex.quote(CONTAINER_NAME)} {shlex.quote(LEGACY_CONTAINER_NAME)} >/dev/null 2>&1 || true; echo OK",
            timeout=30,
        )
        stdin.close()
        return hosts[idx], out.read(64).decode("utf-8", "replace").strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    action = options.get("action", "setup")
    logging.disable(logging.CRITICAL)
    hosts, user, password = load_pod_credentials()
    ctrl_host = options.get("controller", hosts[0])
    ctrl_idx = hosts.index(ctrl_host)

    if action == "cleanup":
        with ThreadPoolExecutor(max_workers=4) as pool:
            res = dict(pool.map(lambda i: stop_container_on_node(i, hosts, user, password), range(len(hosts))))
        print(json.dumps({"status": "PASS", "cleaned": res}, ensure_ascii=False))
        return 0

    if action == "rename_env":
        with ThreadPoolExecutor(max_workers=4) as pool:
            c_states = dict(pool.map(lambda i: start_container_on_node(i, hosts, user, password), range(len(hosts))))
        migrate_py = f"""
import pathlib, shutil
old = pathlib.Path('/mnt/share/dhp-66b9b120')
new = pathlib.Path({SHARE_ROOT!r})
if old.exists() and not new.exists():
    old.rename(new)
elif old.exists() and new.exists():
    shutil.rmtree(old, ignore_errors=True)
pyw = pathlib.Path({PY_WRAPPER!r})
if pyw.is_file():
    txt = pyw.read_text(encoding='utf-8')
    txt = txt.replace('dhp_megamoe_66b9b120', {CONTAINER_NAME!r}).replace('/tmp/dhp-66b9b120-jit-cache', '/tmp/megamoe-ep64-jit-cache')
    pyw.write_text(txt, encoding='utf-8')
    pyw.chmod(0o755)
print('OK')
"""
        with ssh_connect(ctrl_idx, hosts, user, password, attempts=3) as client:
            stdin, out, err = client.exec_command(shlex.join(["python3", "-c", migrate_py]), timeout=30)
            stdin.close()
            st = out.read(256).decode("utf-8", "replace").strip()
        print(json.dumps({"status": "PASS", "containers": len(c_states), "migrate": st}, ensure_ascii=False))
        return 0

    if action == "setup":
        repo_url = options.get("repo_url", "https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git")
        upstream_url = options.get("upstream_url", "https://github.com/baimangmang3/DeepGEMM-Ascend-public.git")
        revisions = options["revisions"]

        # 1. Start persistent containers on all 8 nodes
        with ThreadPoolExecutor(max_workers=4) as pool:
            c_states = dict(pool.map(lambda i: start_container_on_node(i, hosts, user, password), range(len(hosts))))
        if any(v.get("status") == "FAIL" for v in c_states.values()):
            print(re.sub(r"[<>|&$`]", " ", json.dumps({"status": "FAIL", "stage": "containers", "containers": c_states}, ensure_ascii=False))[:3500])
            return 0

        # 2. Bundle & SFTP repo + submodules from green machine to /mnt/share on node 0, then unpack & package
        with ssh_connect(ctrl_idx, hosts, user, password, attempts=3) as client:
            bundle_sizes = {} if options.get("skip_upload") else build_and_upload_bundles(client, repo_url, upstream_url, revisions)
            cmd = shlex.join([
                "python3", "-c", UNPACK_AND_PREPARE_PY,
                SHARE_ROOT, REPO_DIR, RESULTS_DIR, PY_WRAPPER, json.dumps(revisions), CONTAINER_NAME,
            ])
            stdin, out, err = client.exec_command(cmd, timeout=900)
            stdin.close()
            raw = out.read(16000).decode("utf-8", "replace").strip()
            err_txt = err.read(2048).decode("utf-8", "replace").strip()
            rc = out.channel.recv_exit_status()
            if rc != 0:
                print(re.sub(r"[<>|&$`]", " ", json.dumps({
                    "status": "FAIL", "stage": "unpack_prepare", "rc": rc,
                    "out": re.sub(r"[<>|&$`'\"]", " ", raw)[-800:],
                    "err": re.sub(r"[<>|&$`'\"]", " ", err_txt)[-800:],
                }, ensure_ascii=False))[:3500])
                return 0
            res = json.loads(raw)
            res["bundle_sizes"] = bundle_sizes
            res["containers_ok"] = len(c_states)
            print(re.sub(r"[<>|&$`]", " ", json.dumps(res, ensure_ascii=False))[:3500])
        return 0

    if action == "run":
        branch = options["branch"]
        expected_commit = options["expected_commit"]
        timer_mode = int(options.get("timer", 0))
        bs_list = list(options.get("bs", [32, 64, 128, 256, 512, 1024]))
        combine_policy = options.get("combine_policy", "auto")
        routing = options.get("routing", "balanced")
        run_tag = options.get("run_tag", f"pod94-t{timer_mode}")
        timeout_s = int(options.get("timeout_s", 1200))
        port = int(options.get("port", 28361))

        # Check all 8 nodes idle & container running before launching NPU work
        idle_py = (
            "import json, re, subprocess, sys; c=sys.argv[1]; busy=[]; "
            "exec('for d in range(8):\\n"
            " p=subprocess.run([\"npu-smi\",\"info\",\"-t\",\"proc-mem\",\"-i\",str(d)],capture_output=True,text=True,timeout=8)\\n"
            " if p.returncode!=0 or \"No process in device.\" not in p.stdout or re.search(r\"Process id\\\\s*:\",p.stdout,re.I): busy.append(d)'); "
            "chk=subprocess.run(['docker','inspect','-f','{{.State.Running}}',c],capture_output=True,text=True,timeout=8); "
            "print(json.dumps({'busy':busy,'running':(chk.returncode==0 and chk.stdout.strip()=='true')}))"
        )
        def check_idle(idx):
            time.sleep(0.1 * (idx % 4))
            with ssh_connect(idx, hosts, user, password, attempts=3) as c:
                stdin, out, err = c.exec_command(shlex.join(["python3", "-c", idle_py, CONTAINER_NAME]), timeout=30)
                stdin.close()
                raw = out.read(1024).decode("utf-8", "replace").strip()
                rc = out.channel.recv_exit_status()
                return hosts[idx], (json.loads(raw) if rc == 0 and raw else {"busy": [-1], "running": False})
        with ThreadPoolExecutor(max_workers=4) as pool:
            node_chk = dict(pool.map(check_idle, range(len(hosts))))
        bad = {h: v for h, v in node_chk.items() if v.get("busy") or not v.get("running")}
        if bad:
            print(json.dumps({"status": "BUSY", "npu_work_started": False, "nodes": bad}, ensure_ascii=False))
            return 0

        with ssh_connect(ctrl_idx, hosts, user, password, attempts=3) as client:
            wcmd = shlex.join([
                "python3", "-c", ENSURE_WRAPPER_PY,
                SHARE_ROOT, PY_WRAPPER, HOST_ENV_FILE, PY_STUBS_DIR, CONTAINER_NAME,
            ])
            stdin, out, err = client.exec_command(wcmd, timeout=30)
            stdin.close()
            wraw = out.read(256).decode("utf-8", "replace").strip()
            if out.channel.recv_exit_status() != 0 or "OK" not in wraw:
                print(json.dumps({"status": "FAIL", "stage": "ensure_wrapper", "raw": wraw[:200]}))
                return 0

            cmd = shlex.join([
                "python3", "-c", RUN_BENCH_PY,
                REPO_DIR, RESULTS_DIR, PY_WRAPPER, json.dumps(hosts),
                branch, expected_commit, str(timer_mode), json.dumps(bs_list),
                combine_policy, routing, run_tag, str(timeout_s), str(port),
            ])
            stdin, out, err = client.exec_command(cmd, timeout=timeout_s + 120)
            stdin.close()
            raw = out.read(65536).decode("utf-8", "replace").strip()
            rc = out.channel.recv_exit_status()
            if raw:
                cap = 32000 if rc == 0 else 3600
                print(re.sub(r"[<>|&$`]", " ", raw)[:cap])
            else:
                print(json.dumps({"status": "FAIL", "rc": rc, "empty_stdout": True}))
            return 0

    raise ValueError(f"unsupported_action:{action}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        msg = re.sub(r"[<>|&$`'\"]", " ", str(exc))[:400]
        print(json.dumps({"status": "FAIL", "error_type": type(exc).__name__, "msg": msg}, ensure_ascii=False))
        raise SystemExit(0)
