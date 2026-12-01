# Copyright (c) 2026 TileXR Project.
# Stage and parse the TP16 baseline on both nodes while downloads continue independently.
import ast
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import time
import zlib
from prefill_plan import plan
from source_check import BASE, CONTROLLER_SHA

def main():
    task='glm52-prefill-baseline-prepare'
    receipt=BASE/(task+'-1-receipt.json')
    assert not receipt.exists(), 'inspect existing baseline preparation before replay'
    code=(BASE/'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(code).hexdigest()==CONTROLLER_SHA
    settings={}
    for node in ast.parse(code).body:
        if isinstance(node,ast.Assign):
            for target in node.targets:
                if isinstance(target,ast.Name) and target.id in ('HOST','KEY'):
                    settings[target.id]=ast.literal_eval(node.value)
    source=Path(__file__).with_name('prepare_prefill_remote.py').read_text()
    client=Path(__file__).with_name('prefill_client.py').read_text()
    compile(source,'prepare-prefill-remote','exec')
    compile(client,'prefill-client','exec')
    with receipt.open('x') as handle:
        json.dump({'pid':os.getpid(),'started_unix':time.time(),'kernel_launch_requested':False},handle)
    def prepare(rank):
        config=plan(rank)
        config['client_source']=client
        remote='import sys\nsys.argv=["prepare-prefill",'+repr(json.dumps(config))+']\n'+source
        encoded=base64.b64encode(zlib.compress(remote.encode(),9)).decode()
        launcher='import base64,zlib;exec(zlib.decompress(base64.b64decode('+repr(encoded)+')))'
        command=['ssh','-T','-n','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=no',
                 '-o','ConnectTimeout=10','-o','ServerAliveInterval=10','-o','ServerAliveCountMax=3',
                 '-i',settings['KEY'],'-p',str(config['port']),settings['HOST'],'python3 -c '+shlex.quote(launcher)]
        assert len(subprocess.list2cmdline(command))<7800
        result={'rank':rank,'port':config['port'],'status':'FAIL'}
        try:
            process=subprocess.run(command,capture_output=True,timeout=240)
            (BASE/(task+'-'+str(rank)+'.stdout')).write_bytes(process.stdout)
            (BASE/(task+'-'+str(rank)+'.stderr')).write_bytes(process.stderr)
            result['ssh_exit_code']=process.returncode
            if process.stdout:result['result']=json.loads(process.stdout)
            if process.returncode==0 and result.get('result',{}).get('status')=='PREFILL_BASELINE_STAGED_NOT_STARTED':
                result['status']='PASS'
        except Exception as error:result['error_class']=type(error).__name__
        return result
    with ThreadPoolExecutor(max_workers=2) as pool:hosts=list(pool.map(prepare,[0,1]))
    result={'task_id':task,'iteration':1,'kernel_launch_requested':False,'model_start_requested':False,
            'status':'PASS' if all(host['status']=='PASS' for host in hosts) else 'FAIL','hosts':hosts}
    progress=BASE/'glm52-prefill-download-weights-4.json'
    if progress.is_file():
        data=json.loads(progress.read_text())
        result['weight_download']={key:data[key] for key in ['status','verified_files','verified_bytes','expected_bytes','network_retries','active','failures','updated_unix'] if key in data}
    (BASE/(task+'-1.json')).write_text(json.dumps(result))
    print(json.dumps(result))
    return 0 if result['status']=='PASS' else 1

if __name__=='__main__':raise SystemExit(main())
