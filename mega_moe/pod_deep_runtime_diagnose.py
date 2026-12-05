#!/usr/bin/env python3
"""只读诊断部署产物和扩展加载；不创建通信组或申请 NPU。"""
import argparse
import json
import logging
from pathlib import Path
import re
import shlex
import sys
from pod_deep_tilexr_run import PYTHON, RUNTIME_ENV
from pod_ep64_mte_read import connect_hosts

PROBE = r'''
import hashlib,importlib.util,json,pathlib,sys
root=pathlib.Path(sys.argv[1])
report={"manifest":False,"files":{},"extension_import":False,"npu_work_started":False}
try:
 manifest=json.loads((root/'runtime-manifest.json').read_text())
 report['manifest']=True
 report['files']={name:(root/name).is_file() and hashlib.sha256((root/name).read_bytes()).hexdigest()==digest for name,digest in manifest['files'].items()}
 import torch
 import torch_npu
 report['torch']=torch.__version__;report['torch_npu']=torch_npu.__version__
 spec=importlib.util.spec_from_file_location('ds_tilexr_urma_bench_native',root/'build/ds_tilexr_urma_bench_native.so')
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
 report['extension_import']=True
except Exception as error:
 report['error_type']=type(error).__name__;report['error']=str(error)[:600]
print(json.dumps(report))
'''


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path,required=True)
    options=json.loads(parser.parse_args().args_file.read_text())
    revision=options['revision'];assert re.fullmatch(r'[0-9a-f]{40}',revision)
    root=Path.cwd()/'urma-bench'/revision/'pod-deep-runtime-diagnose';root.mkdir(parents=True,exist_ok=True)
    logging.disable(logging.CRITICAL)
    old=Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0,str(old/'urma-bench/ssh-deps'))
    connected={}
    try:
        client=connect_hosts(connected,(4,))[0]
        remote='/tmp/mega-moe-ceab9981-deep-functional-'+revision[:8]
        shell=RUNTIME_ENV+'exec '+shlex.join([PYTHON,'-c',PROBE,remote])
        stdin,out,err=client.exec_command('bash -c '+shlex.quote(shell),timeout=90);stdin.close()
        raw,errors=out.read(),err.read();code=out.channel.recv_exit_status()
        (root/'stdout.log').write_bytes(raw);(root/'stderr.log').write_bytes(errors)
        report=json.loads(raw) if raw else {}
        lines=errors.decode('utf-8',errors='replace').splitlines()
        signals=[line[:500] for line in lines if re.search(r'Error|error|Warning|warning|undefined symbol|cannot open',line)][:5]
        print(json.dumps({'host_index':4,'exit_code':code,'stderr_bytes':len(errors),'stderr_signals':signals,**report}),flush=True)
        assert code==0
        return 0
    finally:
        for client in connected.values():client.close()


if __name__=='__main__':
    raise SystemExit(main())
