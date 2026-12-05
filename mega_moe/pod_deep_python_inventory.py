#!/usr/bin/env python3
"""查找可加载固定 Deep 扩展的 Python 环境，不创建 NPU 上下文。"""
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
root=pathlib.Path(sys.argv[1])
paths=list(pathlib.Path('/home/anaconda3/envs').glob('*/bin/python3'))
paths += [pathlib.Path('/home/anaconda3/bin/python3'),pathlib.Path('/usr/bin/python3')]
metadata="import importlib.metadata as m,json,sys; print(json.dumps({'torch':m.version('torch'),'torch_npu':m.version('torch-npu'),'python_version':list(sys.version_info[:2])}))"
candidates=[]
for path in dict.fromkeys(paths):
 if not path.is_file(): continue
 try:
  p=subprocess.run([str(path),'-c',metadata],capture_output=True,text=True,timeout=8)
  if p.returncode: continue
  row=json.loads(p.stdout)
  if row['python_version'] == [3,11] and row['torch'].split('+')[0]=='2.10.0' and row['torch_npu'].startswith('2.10.0'):
   candidates.append({'python':str(path),**row})
 except Exception: pass
candidates.sort(key=lambda row:(row['torch_npu']!='2.10.0',row['python']))
selected=None;failures=[]
check="import torch,torch_npu,importlib.util,json,sys; s=importlib.util.spec_from_file_location('ds_tilexr_urma_bench_native',sys.argv[1]); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); print(json.dumps({'torch':torch.__version__,'torch_npu':torch_npu.__version__}))"
for row in candidates:
 env=os.environ.copy();prefix=str(pathlib.Path(row['python']).parents[1]);env['LD_LIBRARY_PATH']=prefix+'/lib:'+env.get('LD_LIBRARY_PATH','')
 try:
  p=subprocess.run([row['python'],'-c',check,str(root/'build/ds_tilexr_urma_bench_native.so')],env=env,capture_output=True,text=True,timeout=40)
  if p.returncode==0:
   selected={**row,**json.loads(p.stdout),'extension_import':True,'stderr_bytes':len(p.stderr.encode())};break
  failures.append({'python':row['python'],'exit_code':p.returncode})
 except Exception as error: failures.append({'python':row['python'],'error_type':type(error).__name__})
print(json.dumps({'candidates':candidates,'selected':selected,'import_failures':failures,'npu_work_started':False}))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True,type=Path)
    options=json.loads(parser.parse_args().args_file.read_text());revision=options['revision']
    assert re.fullmatch(r'[0-9a-f]{40}',revision)
    root=Path.cwd()/'urma-bench'/revision/'pod-deep-python-inventory';root.mkdir(parents=True,exist_ok=True)
    logging.disable(logging.CRITICAL)
    old=Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8';sys.path.insert(0,str(old/'urma-bench/ssh-deps'))
    connected={}
    try:
        clients=connect_hosts(connected)
        remote='/tmp/mega-moe-ceab9981-deep-functional-'+revision[:8]
        def inspect(pair):
            node,client=pair
            shell=ENV+'exec '+shlex.join(['timeout','-k','5','180','python3','-c',PROBE,remote])
            stdin,out,err=client.exec_command('bash -c '+shlex.quote(shell),timeout=195);stdin.close()
            raw,errors=out.read(),err.read();code=out.channel.recv_exit_status()
            (root/f'node{node}.stdout').write_bytes(raw);(root/f'node{node}.stderr').write_bytes(errors)
            return {'host_index':node,'exit_code':code,**(json.loads(raw) if raw else {})}
        with ThreadPoolExecutor(max_workers=8) as pool: reports=list(pool.map(inspect,enumerate(clients)))
        report={'revision':revision,'nodes':reports}
        (root/'inventory.json').write_text(json.dumps(report))
        print(json.dumps(report),flush=True)
        return 0
    finally:
        for client in connected.values():client.close()


if __name__=='__main__': raise SystemExit(main())
