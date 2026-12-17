"""父进程及spawn子进程预加载唯一改动的DispatchDomain，执行原ABBA worker。"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys

from rank_offset_contract1217 import BENCH_SHA,sha

HERE=Path(__file__).resolve().parent
PLAN=json.loads((HERE/'benchmark-plan.json').read_text())
assert PLAN['rank_offset_bytes']==1024 and PLAN['host_lock_path']=='/tmp/megamoe-eight-npu.lock'


def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);sys.modules[name]=module;spec.loader.exec_module(module)
    return module


assert sha(HERE/'rank_offset_dispatch.py')==PLAN['generated']['rank_offset_dispatch.py']
load('megamoe_tilexr_dispatch',HERE/'rank_offset_dispatch.py')
assert sha(HERE/'abba_pushonly_bench.py')==BENCH_SHA
benchmark=load('fixed_abba_rank_offset',HERE/'abba_pushonly_bench.py')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for name in ('snapshot','work','output'):parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--master',required=True);parser.add_argument('--port',type=int,required=True)
    parser.add_argument('--domain',type=int,required=True);parser.add_argument('--phase',choices=('perf',),required=True)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    os.environ['MEGAMOE_RANK_OFFSET_EVIDENCE']=str(args.output)
    import torch
    torch.multiprocessing.spawn(benchmark.worker,args=(args,),nprocs=8)
