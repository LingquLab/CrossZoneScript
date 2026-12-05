#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""获取固定迁移提交并读取绿区两台 Pod 的构建依赖，不占卡、不启动算子。"""
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'urma48'))
from deploy_run import connect_recovery, remote

REVISION='9c1568875cde68b6946ca6093360cd876f2122e2'
ROOT=Path.cwd()/'deep-urma-functional'/REVISION


def source():
    stage='source_init'
    try:
        repo=ROOT/'source-git'
        repo.mkdir()
        def git(args,seconds=120):
            with (ROOT/'git.log').open('ab') as log:
                p=subprocess.run(['git','-c','core.longpaths=true',*args],cwd=repo,
                    stdout=subprocess.PIPE,stderr=log,timeout=seconds)
                log.write(p.stdout)
            if p.returncode:
                raise RuntimeError('GIT_FAILED')
            return p.stdout.decode(errors='replace').strip()
        git(['init'])
        git(['remote','add','origin','https://gitcode.com/Yancy_/exp.git'])
        stage='fetch_exact_commit'
        git(['fetch','--depth','1','origin',REVISION])
        stage='checkout'
        git(['checkout','--detach',REVISION])
        assert git(['rev-parse','HEAD'])==REVISION
        stage='submodules'
        git(['submodule','update','--init','--depth','1','third-party/deep-jit','third-party/magic_enum'],240)
        return {'status':'PASS','revision':REVISION,'submodules':git(['submodule','status','third-party/deep-jit','third-party/magic_enum']).splitlines()}
    except Exception as exc:
        return {'status':'FAIL','stage':stage,'error_type':type(exc).__name__}


def environments():
    rows=[]
    code=r'''import json,os,pathlib,shutil,subprocess
roots=[p for p in [pathlib.Path('/usr/local/Ascend/ascend-toolkit/latest'),
 pathlib.Path('/usr/local/Ascend/cann-9.2.0'),pathlib.Path('/usr/local/Ascend/cann-9.3.0')] if p.is_dir()]
cann=[]
for root in roots:
    resolved=root.resolve()
    cann.append({'root':str(resolved),'bisheng':any((root/p).is_file() for p in ('bin/bisheng','tools/bisheng_compiler/bin/bisheng')),
        'hcomm_header':(root/'include/hcomm/hcomm_res.h').is_file(),
        'hccl_graph_header':(root/'include/hccl/hccl_rank_graph.h').is_file(),
        'gemm_syrk_header':(root/'include/aclnnop/aclnn_gemm_syrk.h').is_file()})
interpreters=[]
for candidate in [shutil.which('python3'),'/home/anaconda3/bin/python','/usr/local/bin/python3']:
    if candidate and pathlib.Path(candidate).is_file() and candidate not in interpreters:
        interpreters.append(candidate)
checks=[]
probe="import json,importlib.util; print(json.dumps({n:importlib.util.find_spec(n) is not None for n in ('torch','torch_npu','deep_gemm','ninja','tree_sitter','tree_sitter_cpp','tilelang')}))"
for python in interpreters:
    try:
        p=subprocess.run([python,'-c',probe],capture_output=True,text=True,timeout=15)
        row={'python':python,'exit_code':p.returncode}
        if p.returncode==0:
            row['modules']=json.loads(p.stdout)
        checks.append(row)
    except (OSError,subprocess.TimeoutExpired):
        checks.append({'python':python,'probe_failed':True})
cxx=shutil.which('g++')
version=''
if cxx:
    p=subprocess.run([cxx,'-dumpfullversion'],capture_output=True,text=True,timeout=5)
    if p.returncode==0:version=p.stdout.strip()
print(json.dumps({'cann':cann,'python':checks,'gxx_version':version,
    'free_tmp_gib':round(shutil.disk_usage('/tmp').free/1024**3,1)}))
'''
    for node in (0,1):
        row={'node':node}
        try:
            with connect_recovery(node,[]) as client:
                row.update(remote(client,code,90))
        except Exception as exc:
            row['error_type']=type(exc).__name__
        rows.append(row)
    return rows


def main():
    logging.disable(logging.CRITICAL)
    (Path.cwd()/'urma-bench').mkdir(exist_ok=True)
    prior=Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0,str(prior/'urma-bench'/'ssh-deps'))
    ROOT.mkdir(parents=True,exist_ok=True)
    with (ROOT/'prepare-attempt.json').open('x') as stream:
        json.dump({'revision':REVISION,'target':'EP16 functional'},stream)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending=pool.submit(source)
        nodes=environments()
        fetched=pending.result()
    report={'revision':REVISION,'source':fetched,'nodes':nodes,'operator_started':False}
    (ROOT/'prepare-summary.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report),flush=True)
    return 0 if fetched['status']=='PASS' and all('error_type' not in r for r in nodes) else 2


if __name__=='__main__':
    raise SystemExit(main())
