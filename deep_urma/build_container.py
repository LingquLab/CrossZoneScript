#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""在专用目录获取固定提交，调用仓库 P257 构建器并验证隔离安装的接口。"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

REVISION='9c1568875cde68b6946ca6093360cd876f2122e2'
REPO='https://gitcode.com/WUHUastronaut/megaMOE.git'


def main():
    root=Path(sys.argv[1]).resolve()
    report={'revision':REVISION,'status':'FAIL','operator_started':False,
            'build_mode':'repository_P257_host_compatibility'}
    stage='claim'
    try:
        with (root/'build-attempt.json').open('x') as f:json.dump({'revision':REVISION},f)
        logs=root/'logs';logs.mkdir()
        def run(label,argv,cwd=None,seconds=120,env=None):
            with (logs/(label+'.log')).open('wb') as f:
                p=subprocess.run(argv,cwd=cwd,stdout=f,stderr=subprocess.STDOUT,timeout=seconds,env=env)
            if p.returncode:raise RuntimeError(label+'_FAILED')
        source=root/'source'
        stage='source_fetch'
        run('clone',['git','clone','--no-checkout','--depth','1','--branch','codex/tilexr-urma-bench-deep',REPO,str(source)],seconds=180)
        run('fetch',['git','fetch','--depth','1','origin',REVISION],cwd=source)
        run('checkout',['git','checkout','--detach',REVISION],cwd=source)
        sha=subprocess.check_output(['git','rev-parse','HEAD'],cwd=source,timeout=10).decode().strip()
        assert sha==REVISION
        stage='submodules'
        run('submodules',['git','submodule','update','--init','--depth','1','third-party/deep-jit','third-party/magic_enum'],cwd=source,seconds=300)
        report['submodules']={}
        for name,expected in [('deep-jit','18fe520b0473fc45d32d2f0e86923da707de19ab'),('magic_enum','b233b96e49d371bad00300f59b5ba581100b8745')]:
            actual=subprocess.check_output(['git','rev-parse','HEAD'],cwd=source/'third-party'/name,timeout=10).decode().strip()
            assert actual==expected
            report['submodules'][name]=actual
        stage='compatibility_inputs'
        donor=root/'donor';donor.mkdir()
        original=Path('/deepep-test/ds-timer-build/main-timer/shim_compat')
        assert hashlib.sha256((original/'format').read_bytes()).hexdigest()=='4db72fc28cfc70c00599e2f2921225bab89ae28224ff2db0e0b0a904392138e8'
        shutil.copytree(original,donor/'shim_compat')
        (donor/'third-party').mkdir()
        for name in ('deep-jit','magic_enum'):
            shutil.copytree(source/'third-party'/name,donor/'third-party'/name,ignore=shutil.ignore_patterns('.git'))
        stage='wheel_build'
        env={**os.environ,'MAX_JOBS':'4','PIP_DISABLE_PIP_VERSION_CHECK':'1'}
        run('wheel',['bash',str(source/'scripts/build_dispatch_pair_ep64_x.sh'),sys.executable,
                     str(root/'wheel'),str(donor)],cwd=source,seconds=1800,env=env)
        wheel_name=(root/'wheel/wheel-name.txt').read_text().strip()
        assert Path(wheel_name).name==wheel_name
        wheel=root/'wheel'/wheel_name
        report['wheel_name']=wheel_name
        report['wheel_sha256']=hashlib.sha256(wheel.read_bytes()).hexdigest()
        report['build_directory']=(root/'wheel/build-dir.txt').read_text().strip()
        stage='isolated_install'
        run('install',[sys.executable,'-m','pip','install','--no-deps','--no-compile','--target',str(root/'python'),str(wheel)],seconds=120,env=env)
        stage='import_api'
        probe="import json,deep_gemm; from pathlib import Path; assert Path(deep_gemm.__file__).is_relative_to(Path("+repr(str(root/'python'))+")); e=deep_gemm._C.experimental; assert hasattr(e,'TileXRUrmaBenchSession'); assert hasattr(e,'tilexr_urma_bench_required_arena_bytes'); print(json.dumps({'import_pass':True,'experimental_api_present':True}))"
        run('import',[sys.executable,'-c',probe],cwd=root,seconds=90,env={**env,'PYTHONPATH':str(root/'python')})
        report.update(status='PASS',import_api_pass=True)
    except Exception as exc:
        report.update(stage=stage,error_type=type(exc).__name__)
    (root/'build-summary.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report),flush=True)
    return 0 if report['status']=='PASS' else 2


if __name__=='__main__':raise SystemExit(main())
