"""在节点65设备0运行固定候选的稳定输入探针，不修改候选或正式benchmark。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess as sp
import sys

ROOT = Path('/home/cyj/combine32-compare')
FOLDER = ROOT / 'tilexr1216/offline-v2'
SOURCE = ROOT / 'tilexr-reduce1216'
PIN = 'c6b9053535e338f7173e74f3f0a4aa84900bfc06'


def run_inside():
    meta = json.loads((SOURCE/'ep32-build-source.json').read_text())
    assert meta['original_revision']==PIN
    for name,digest in meta['kernel_sha256'].items():
        assert hashlib.sha256((SOURCE/name).read_bytes()).hexdigest()==digest
    native=[json.loads(path.read_text())['compiler_options'] for path in
        (ROOT/'tilexr-reduce1216-work/jit').rglob('meta.json') if path.parent.name.startswith('mega_moe_dispatch_urma.')]
    assert native and all('-std=c++17' in row['extra_bisheng_flags'] for row in native)
    archs={row['arch'] for row in native}
    assert len(archs)==1
    arch=archs.pop()
    assert isinstance(arch,int) and 0<arch<10000
    toolkit=Path(os.environ['ASCEND_HOME_PATH'])
    compile_args=[str(toolkit/'bin/bisheng'),'-O3','--npu-arch=dav-'+str(arch),'--cce-aicore-only',
        '-mllvm','-enable-hiipu-vf-loop-unroll','-mllvm','-cce-aicore-dcpreload-args=false',
        '--cce-disable-vf-stack-reserved-ubuf','-std=c++17','-DDEEP_GEMM_DISPATCH_TIMER=0',
        '-DDEEP_GEMM_DISPATCH_TILEXR=1','-DDEEP_GEMM_TILEXR_OP_MODE=2','-DDEEP_GEMM_COMBINE_SENTINEL=1',
        '-I'+str(SOURCE/'deep_gemm/include'),'-I'+str(ROOT/'tilexr-reduce1216-work/TileXR/include'),
        '-I'+str(toolkit/'aarch64-linux/asc/include/adv_api'),str(FOLDER/'sentinel_reduce_offline.asc'),
        '-o',str(FOLDER/'probe.rel.o')]
    commands=[compile_args,[str(toolkit/'bin/ld.lld'),'-m','aicorelinux','-Ttext','0','--no-mmap-output-file',
        str(FOLDER/'probe.rel.o'),'-o',str(FOLDER/'probe.o')],
        [str(toolkit/'tools/hcc/bin/aarch64-target-linux-gnu-g++'),'-std=c++17','-O2',
         '-I'+str(toolkit/'include'),str(FOLDER/'sentinel_reduce_offline_host.cpp'),
         '-L'+str(toolkit/'lib64'),'-Wl,-rpath,'+str(toolkit/'lib64'),'-lascendcl','-o',str(FOLDER/'probe-host')]]
    for index,command in enumerate(commands):
        result=sp.run(command,capture_output=True,text=True,timeout=180)
        (FOLDER/f'compile-{index}.log').write_text(result.stdout+'\n'+result.stderr)
        if result.returncode:
            errors=[line[:350] for line in (result.stdout+'\n'+result.stderr).splitlines() if 'error:' in line or 'Error' in line]
            print(json.dumps(dict(stage='SENTINEL_OFFLINE_COMPILE_FAILED',command_index=index,errors=errors[:4])),flush=True)
            return result.returncode
    result=sp.run([str(FOLDER/'probe-host'),'0',str(FOLDER/'probe.o')],capture_output=True,text=True,timeout=120)
    (FOLDER/'probe.log').write_text(result.stdout+'\n'+result.stderr)
    rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows:print(json.dumps(row),flush=True)
    assert result.returncode==0 and len(rows)==5 and all(row['pass'] for row in rows), 'OFFLINE_SCENARIO_FAILED'
    return 0


def run_host():
    import fcntl
    receipt=FOLDER/'receipt.json'
    if receipt.exists():
        saved=json.loads(receipt.read_text())
        assert saved['revision']==PIN and len(saved['scenarios'])==5 and all(row['pass'] for row in saved['scenarios'])
        print(json.dumps(dict(saved,reused=True)),flush=True)
        return 0
    log=FOLDER/'image-run.log'
    assert not log.exists(), 'PREVIOUS_OFFLINE_EXECUTION_REQUIRES_READ_ONLY_RECOVERY'
    probe=sp.run(['timeout','5','npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=7)
    if probe.returncode or 'No process in device.' not in probe.stdout:
        print(json.dumps(dict(stage='SENTINEL_OFFLINE_WAITING',node=65,device=0)),flush=True)
        return 0
    with (ROOT/'eight-npu.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        script='set -eo pipefail\nsource '+shlex.quote(str(ROOT/'tilexr1216/recipe/run-env.sh'))+'\n'
        script+='python3 '+shlex.quote(str(Path(__file__)))+' --inside\n'
        with log.open('x') as stream:
            result=sp.run(['timeout','-k','20s','650s','bash','/home/cyj/verified32-sentinel/run-image.sh',
                '/bin/bash','-c',script],stdout=stream,stderr=sp.STDOUT,timeout=680)
    rows=[json.loads(line) for line in log.read_text(errors='replace').splitlines() if line.startswith('{')]
    scenarios=[row for row in rows if row.get('stage')=='SENTINEL_OFFLINE_SCENARIO']
    if result.returncode:
        errors=[line[:350] for line in log.read_text(errors='replace').splitlines()
            if 'error:' in line or 'Error:' in line or 'AssertionError' in line]
        print(json.dumps(dict(stage='SENTINEL_OFFLINE_FAILED',exit_code=result.returncode,
            evidence=[row for row in rows if row.get('stage','').startswith('SENTINEL_OFFLINE')],errors=errors[:4])),flush=True)
        return result.returncode
    assert len(scenarios)==5 and all(row['pass'] for row in scenarios)
    assert not any('/home/cyj/verified32-sentinel/.image-run.' in line for line in Path('/proc/self/mountinfo').read_text().splitlines())
    saved=dict(stage='SENTINEL_OFFLINE_VERIFIED',revision=PIN,node=65,device=0,scenarios=scenarios,
        stable_input_repeats=64,synthetic_partial_state=True,online_arrival_not_proven=True,temporary_mounts=0)
    receipt.write_text(json.dumps(saved,indent=2))
    print(json.dumps(saved),flush=True)
    return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--inside',action='store_true')
    args=parser.parse_args()
    raise SystemExit(run_inside() if args.inside else run_host())
