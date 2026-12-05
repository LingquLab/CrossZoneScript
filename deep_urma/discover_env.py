#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""查找两台绿区 Pod 的已有 Python 环境和编译工具，不安装软件、不调用设备。"""
import json
import logging
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'urma48'))
from deploy_run import connect_recovery, remote


def main():
    logging.disable(logging.CRITICAL)
    prior=Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0,str(prior/'urma-bench'/'ssh-deps'))
    rows=[]
    code=r'''import json,pathlib,subprocess,os
candidates=set()
patterns=[('/home/anaconda3','envs/*/bin/python'),('/opt','*/envs/*/bin/python'),
 ('/root','miniconda3/envs/*/bin/python'),('/root','anaconda3/envs/*/bin/python'),
 ('/root','.conda/envs/*/bin/python'),('/home','*/.conda/envs/*/bin/python'),
 ('/root','*/venv/bin/python'),('/root','*/.venv/bin/python'),
 ('/tmp','*/venv/bin/python'),('/tmp','*/.venv/bin/python'),
 ('/home','*/venv/bin/python'),('/home','*/*/venv/bin/python')]
for base,pattern in patterns:
    for p in pathlib.Path(base).glob(pattern):
        if p.is_file():candidates.add(str(p))
registry=pathlib.Path.home()/'.conda/environments.txt'
if registry.is_file():
    for line in registry.read_text().splitlines()[:64]:
        p=pathlib.Path(line.strip())/'bin/python'
        if p.is_file():candidates.add(str(p))
probe="import json,importlib.util; print(json.dumps({n:importlib.util.find_spec(n) is not None for n in ('torch','torch_npu','deep_gemm','ninja','tree_sitter','tree_sitter_cpp','tilelang')}))"
checks=[]
for python in sorted(candidates)[:24]:
    try:
        p=subprocess.run([python,'-c',probe],capture_output=True,text=True,timeout=10)
        row={'python':python,'exit_code':p.returncode}
        if p.returncode==0:row['modules']=json.loads(p.stdout)
        checks.append(row)
    except (OSError,subprocess.TimeoutExpired,ValueError):
        checks.append({'python':python,'probe_failed':True})
compilers=[]
for pattern in ('/usr/bin/g++*','/opt/*/bin/g++','/usr/local/*/bin/g++'):
    for p in pathlib.Path('/').glob(pattern.lstrip('/')):
        if p.is_file() and os.access(p,os.X_OK):compilers.append(str(p))
root=pathlib.Path('/usr/local/Ascend/cann-9.2.0')
headers=[str(p.relative_to(root)) for base in ('include','aarch64-linux/include')
         for p in (root/base).glob('**/*gemm*syrk*') if p.is_file()][:10]
print(json.dumps({'python_candidates_total':len(candidates),'python_environments':checks,
    'compiler_candidates':sorted(set(compilers))[:16],'gemm_syrk_headers':headers}))
'''
    for node in (0,1):
        row={'node':node}
        try:
            with connect_recovery(node,[]) as client:
                row.update(remote(client,code,300))
        except Exception as exc:row['error_type']=type(exc).__name__
        rows.append(row)
    root=Path.cwd()/'deep-urma-functional'/'9c1568875cde68b6946ca6093360cd876f2122e2'
    (root/'environment-discovery.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    print(json.dumps({'nodes':rows}),flush=True)
    return 0 if all('error_type' not in row for row in rows) else 2


if __name__=='__main__':
    raise SystemExit(main())
