#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""在单个容器内启动 EP16 的八个 rank，保存日志并核对功能完成标记。"""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys


def main():
    root=Path(sys.argv[1]);node=int(sys.argv[2]);master=sys.argv[3]
    report={'node':node,'status':'FAIL','direction':'write','pack':1,'world':16}
    stage='identity'
    try:
        manifest=json.loads((root/'functional-manifest.json').read_text())
        for name,digest in manifest['files'].items():
            assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest
        python_root=Path(manifest.get('python_root',str(root/'python')))
        stage='isolated_install'
        if node==1 and python_root==root/'python':
            assert not (root/'python').exists()
            with (root/'install-functional.log').open('wb') as log:
                p=subprocess.run([sys.executable,'-m','pip','install','--no-deps','--no-compile','--target',str(root/'python'),str(root/manifest['wheel'])],
                    stdout=log,stderr=subprocess.STDOUT,timeout=120)
            assert p.returncode==0
        env={**os.environ,'PYTHONPATH':str(python_root),'DG_JIT_CACHE_DIR':str(root/'jit-functional'),
             'DG_JIT_LAUNCH_TIMEOUT':'120','HCCL_CONNECT_TIMEOUT':'180','OMP_NUM_THREADS':'1',
             'PIP_DISABLE_PIP_VERSION_CHECK':'1'}
        if manifest.get('auto_npu_port'):
            env['HCCL_NPU_SOCKET_PORT_RANGE']='auto'
        report.update(revision=manifest['revision'],wheel_sha256=manifest['files'][manifest['wheel']],
                      hccl_npu_socket_port_range=env.get('HCCL_NPU_SOCKET_PORT_RANGE'))
        stage='import'
        probe="import deep_gemm; from pathlib import Path; assert Path(deep_gemm.__file__).is_relative_to(Path("+repr(str(python_root))+")); assert hasattr(deep_gemm._C.experimental,'TileXRUrmaBenchSession')"
        with (root/'import-functional.log').open('wb') as log:
            p=subprocess.run([sys.executable,'-c',probe],cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=90)
        assert p.returncode==0
        stage='claim'
        with (root/'write-k1-attempt.json').open('x') as f:json.dump({'node':node,'world':16},f)
        output=root/'write-k1-result.json'
        entry=root/'functional_entry.py'
        entry.write_text("import os,runpy,sys\nfrom pathlib import Path\np=Path(__file__).with_name('runner.py')\nsys.argv[0]=str(p)\ntry:\n    runpy.run_path(str(p),run_name='__main__')\nexcept SystemExit as e:\n    if e.code not in (None,0): raise\nprint('FUNCTIONAL_PASS rank='+os.environ['RANK'],flush=True)\n")
        argv=[sys.executable,'-m','torch.distributed.run','--nnodes','2','--nproc-per-node','8',
            '--node-rank',str(node),'--master-addr',master,'--master-port',str(manifest.get('master_port',32450)),'--max-restarts','0',
            str(entry),'--hiddens','5120','--bs-list','32','--directions','write','--packs','1',
            '--modes','flat64p','--topologies','16x4','--warmup','1','--samples','1','--output',str(output)]
        stage='run'
        with (root/'write-k1-launch.log').open('wb') as log:
            proc=subprocess.Popen(argv,cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
            try:rc=proc.wait(timeout=900)
            finally:
                try:os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                proc.wait()
        report['exit_code']=rc
        stage='validate'
        text=(root/'write-k1-launch.log').read_text(errors='replace')
        report['pass_ranks']=[rank for rank in range(node*8,(node+1)*8) if f'FUNCTIONAL_PASS rank={rank}\n' in text]
        assert rc==0 and len(report['pass_ranks'])==8
        if node==0:
            result=json.loads(output.read_text())
            assert result['world']==16 and result['warmup']==1 and result['samples']==1
            assert len(result['cases'])==1
            case=result['cases'][0]
            assert case['direction']=='write' and case['pack']==1 and case['bs']==32 and case['hidden']==5120
            assert case['cores']==16 and case['jetties_per_core']==4 and case['row_bytes']==10240
            assert case['total_clos_bytes']>0
            report['case']={k:case[k] for k in ('key','row_bytes','total_clos_bytes','rank0_wqe_count','rank0_doorbells','rank0_sge_hist')}
        report['status']='PASS'
    except Exception as exc:report.update(stage=stage,error_type=type(exc).__name__)
    (root/'write-k1-summary.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report),flush=True)
    return 0 if report['status']=='PASS' else 2


if __name__=='__main__':raise SystemExit(main())
