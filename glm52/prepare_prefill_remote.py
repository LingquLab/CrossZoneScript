# Copyright (c) 2026 TileXR Project.
# Validate actual installed serve arguments and stage commands; do not start the model.
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time

ROOT=Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
config=json.loads(sys.argv[1])
assert config['rank'] in (0,1) and config['model_start_requested'] is False
assert json.loads((ROOT/'engine-imports-1.json').read_text())['status']=='ENGINE_IMPORTS_PASSED'
work=ROOT/'prefill-baseline-1'
work.mkdir(exist_ok=False)
(work/'preparation-receipt.json').write_text(json.dumps({'pid':os.getpid(),'started_unix':time.time(),'kernel_launch_requested':False}))
(work/'plan.json').write_text(json.dumps(config))
report={'status':'FAIL','rank':config['rank'],'port':config['port'],'kernel_launch_requested':False,
        'model_start_requested':False,'weights_loaded':False,'tensor_allocation_requested':False}
try:
    client=config.pop('client_source')
    compile(client,'prefill_client.py','exec')
    (work/'prefill_client.py').write_text(client)
    report['client_sha256']=hashlib.sha256(client.encode()).hexdigest()
    probe='''import json,sys
from vllm.entrypoints.launchers.cli_args import make_arg_parser,validate_parsed_serve_args
from vllm.utils.argparse_utils import FlexibleArgumentParser
config=json.loads(sys.argv[1])
parser=make_arg_parser(FlexibleArgumentParser())
args=parser.parse_args(config['arguments'])
validate_parsed_serve_args(args)
assert args.tensor_parallel_size==16 and args.nnodes==2 and args.node_rank==config['rank']
assert args.enforce_eager and args.enable_prefix_caching is False and args.load_format=='auto'
assert args.max_num_batched_tokens==8192 and args.max_num_seqs==1
print(json.dumps({'status':'PASS','tp':args.tensor_parallel_size,'nnodes':args.nnodes,'rank':args.node_rank,'eager':args.enforce_eager,'prefix_caching':args.enable_prefix_caching}))
'''
    (work/'validate_arguments.py').write_text(probe)
    prefix=('source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1\n'
            'source /usr/local/Ascend/nnal/atb/set_env.sh >/dev/null 2>&1\n'
            'export LD_LIBRARY_PATH=/usr/local/Ascend/driver/lib64/driver:${LD_LIBRARY_PATH:-}\n'
            'export PATH='+shlex.quote(str(ROOT/'env/bin'))+':"$PATH"\n')
    settings=''.join('export '+name+'='+shlex.quote(value)+'\n' for name,value in config['environment'].items())
    validate='set -e\n'+prefix+settings+'exec '+shlex.join([str(ROOT/'env/bin/python'),'-I','-B',str(work/'validate_arguments.py'),json.dumps(config)])
    process=subprocess.run(['bash','--noprofile','--norc','-c',validate],capture_output=True,text=True,timeout=180)
    (work/'validate-arguments.stdout').write_text(process.stdout)
    (work/'validate-arguments.stderr').write_text(process.stderr)
    report['argument_validation_exit_code']=process.returncode
    assert process.returncode==0
    report['argument_validation']=json.loads(process.stdout.strip().splitlines()[-1])
    command=['vllm','serve']+config['arguments']
    script='#!/usr/bin/env bash\nset -euo pipefail\n'+prefix+settings+'exec '+shlex.join(command)+'\n'
    (work/'serve.sh').write_text(script)
    report['serve_script_sha256']=hashlib.sha256(script.encode()).hexdigest()
    report['prerequisites']=['download iteration 4 PASS with all 112 verified files',
                             'fresh 8/8 idle on both selected nodes','master and API ports available']
    report['status']='PREFILL_BASELINE_STAGED_NOT_STARTED'
except Exception as error:report['error_class']=type(error).__name__
(work/'preparation-result.json').write_text(json.dumps(report))
print(json.dumps(report))
raise SystemExit(0 if report['status']=='PREFILL_BASELINE_STAGED_NOT_STARTED' else 1)
