#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""验证固定源码归档，在本任务独占目录构建 SDK 和带宽程序并记录哈希。"""
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile


def main():
    root = Path(sys.argv[1]).resolve()
    report = {'status': 'FAIL'}
    stage = 'claim'
    try:
        with (root / 'build-attempt.json').open('x') as f:
            json.dump({'started': True}, f)
        manifest = json.loads((root / 'source-manifest.json').read_text())
        report['revision'] = manifest['revision']
        stage = 'verify_extract'
        for item in manifest['archives']:
            archive = root / item['file']
            assert hashlib.sha256(archive.read_bytes()).hexdigest() == item['sha256']
            dest = root / item['destination']
            dest.mkdir(parents=True, exist_ok=True)
            with tarfile.open(archive) as tar:
                for member in tar.getmembers():
                    assert (dest / member.name).resolve().is_relative_to(dest.resolve())
                    assert member.isfile() or member.isdir()
                tar.extractall(dest, filter='data')
        source, sdk, install, bench = (root / name for name in ('source','sdk-build','install','bench-build'))
        logs = root / 'logs'
        logs.mkdir(exist_ok=True)
        prefix = ('set -eo pipefail; source /usr/local/Ascend/ascend-toolkit/set_env.sh; cd ' +
                  shlex.quote(str(source)) + '; source scripts/common_env.sh; ')
        commands = [
            ('sdk_configure', ['cmake','-S',str(source),'-B',str(sdk),
             '-DCMAKE_INSTALL_PREFIX='+str(install),'-DCMAKE_INSTALL_LIBDIR=lib',
             '-DBUILD_TESTING=OFF','-DTILEXR_BUILD_UNITEST=OFF','-DTILEXR_BUILD_TESTS=OFF',
             '-DTILEXR_BUILD_EP=OFF','-DTILEXR_BUILD_DIAGNOSTICS=ON',
             '-DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950'], 120),
            ('sdk_build', ['cmake','--build',str(sdk),'-j8'], 600),
            ('sdk_install', ['cmake','--install',str(sdk)], 90),
            ('bench_configure', ['cmake','-S',str(source/'tools/urma_coalesce_bench'),'-B',str(bench),
             '-DTILEXR_INSTALL='+str(install)], 120),
            ('bench_build', ['cmake','--build',str(bench),'-j8'], 480),
        ]
        for stage, argv, seconds in commands:
            with (logs / (stage+'.log')).open('wb') as log:
                proc = subprocess.run(['bash','-c',prefix+shlex.join(argv)],
                                      stdout=log,stderr=subprocess.STDOUT,timeout=seconds)
            report[stage] = proc.returncode
            if proc.returncode:
                raise RuntimeError('BUILD_FAILED')
        stage = 'runtime_link'
        ld = subprocess.run(['bash','-c',prefix+'export LD_LIBRARY_PATH='+shlex.quote(str(install/'lib'))+
             ':"${LD_LIBRARY_PATH:-}"; ldd '+shlex.quote(str(bench/'urma_bench'))],
             capture_output=True,text=True,timeout=20)
        (logs/'ldd.log').write_text(ld.stdout+ld.stderr)
        assert ld.returncode == 0 and not ld.stderr and 'not found' not in ld.stdout and '/devlib/' not in ld.stdout
        assert '/driver/lib64/driver/libascend_hal.so' in ld.stdout
        stage = 'artifact_hashes'
        names = ['bench-build/urma_bench','bench-build/urma_coalesce_kernel.o',
                 'install/lib/libtile-comm.so','install/lib/libtilexr-diagnostics.so',
                 'install/lib/tilexr/kernels/tilexr_diagnostics_op.o']
        report['artifacts'] = {name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in names}
        report.update(status='PASS', runtime_link_check=True)
    except Exception as exc:
        report.update(stage=stage,error_type=type(exc).__name__)
    (root/'build-summary.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report),flush=True)
    return 0 if report['status']=='PASS' else 2


if __name__ == '__main__':
    raise SystemExit(main())
