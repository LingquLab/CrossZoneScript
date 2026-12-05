#!/usr/bin/env python3
"""查询 Pod 0/7 的 Python 元数据和现有扩展加载错误，不启动 NPU。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import re
import shlex
import sys
from pod_ep64_mte_read import connect_hosts
from pod_hccl_qualify import ENV

PROBE = r'''
import json,os,pathlib,subprocess,sys
root=pathlib.Path(sys.argv[1]); index=int(sys.argv[2])
paths=[]
for base in ('/home/anaconda3','/root/anaconda3','/opt/conda','/root/miniconda3'):
 prefix=pathlib.Path(base);paths += list((prefix/'envs').glob('*/bin/python3'))+[prefix/'bin/python3']
paths += [pathlib.Path('/usr/bin/python3'),pathlib.Path('/usr/local/bin/python3')]
check="import importlib.metadata as m,json,sys; out={'python_version':list(sys.version_info[:2])};\nfor key,package in [('torch','torch'),('torch_npu','torch-npu')]:\n try: out[key]=m.version(package)\n except m.PackageNotFoundError: out[key]=None\nprint(json.dumps(out))"
rows=[];loads=[]
for path in dict.fromkeys(paths):
 if not path.is_file():continue
 try:
  p=subprocess.run([str(path),'-c',check],capture_output=True,text=True,timeout=8)
  if p.returncode:continue
  row={'python':str(path),**json.loads(p.stdout)};rows.append(row)
  if row.get('torch_npu') and row['python_version']==[3,11] and row.get('torch','').startswith('2.10.'):
   env=os.environ.copy();env['LD_LIBRARY_PATH']=str(path.parents[1]/'lib')+':'+env.get('LD_LIBRARY_PATH','')
   code="import torch,torch_npu,importlib.util,sys; s=importlib.util.spec_from_file_location('ds_tilexr_urma_bench_native',sys.argv[1]); m=importlib.util.module_from_spec(s);s.loader.exec_module(m); print('IMPORT_PASS')"
   q=subprocess.run([str(path),'-c',code,str(root/'build/ds_tilexr_urma_bench_native.so')],env=env,capture_output=True,text=True,timeout=35)
   lines=q.stderr.splitlines();errors=[s[:700] for s in lines if any(x in s for x in ('Error:','undefined symbol','cannot open shared object','No such file'))]
   loads.append({'python':str(path),'exit_code':q.returncode,'errors':errors[-3:]})
 except Exception as e: rows.append({'python':str(path),'error_type':type(e).__name__})
print(json.dumps({'host_index':index,'environments':rows,'extension_loads':loads,'npu_work_started':False}))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True,type=Path)
    revision=json.loads(parser.parse_args().args_file.read_text())['revision'];assert re.fullmatch(r'[0-9a-f]{40}',revision)
    root=Path.cwd()/'urma-bench'/revision/'pod-deep-env-recover';root.mkdir(parents=True,exist_ok=True)
    logging.disable(logging.CRITICAL)
    old=Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8';sys.path.insert(0,str(old/'urma-bench/ssh-deps'))
    connected={}
    try:
        indices=(0,7);clients=connect_hosts(connected,indices)
        remote='/tmp/mega-moe-ceab9981-deep-functional-'+revision[:8]
        def probe(pair):
            index,client=pair
            shell=ENV+'exec '+shlex.join(['timeout','-k','5','150','python3','-c',PROBE,remote,str(index)])
            stdin,out,err=client.exec_command('bash -c '+shlex.quote(shell),timeout=165);stdin.close()
            raw,errors=out.read(),err.read();code=out.channel.recv_exit_status()
            (root/f'node{index}.stdout').write_bytes(raw);(root/f'node{index}.stderr').write_bytes(errors)
            return {'exit_code':code,**(json.loads(raw) if raw else {'host_index':index})}
        with ThreadPoolExecutor(max_workers=2) as pool: rows=list(pool.map(probe,zip(indices,clients)))
        (root/'summary.json').write_text(json.dumps(rows));print(json.dumps({'nodes':rows}),flush=True)
        return 0
    finally:
        for client in connected.values():client.close()


if __name__=='__main__':raise SystemExit(main())
