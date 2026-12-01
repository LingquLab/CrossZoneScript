# Copyright (c) 2026 TileXR Project.
# Read the running download checkpoint and probe only the prepared node's engine imports.
import ast
import base64
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import time
import zlib
from source_check import BASE, CONTROLLER_SHA

def main():
    task='glm52-prefill-engine-imports'
    result={'task_id':task,'iteration':1,'kernel_launch_requested':False,'status':'FAIL'}
    progress=BASE/'glm52-prefill-download-weights-3.json'
    if progress.is_file():
        data=json.loads(progress.read_text())
        result['weight_download']={key:data[key] for key in ['status','verified_files','verified_bytes','expected_bytes','active','failures','updated_unix'] if key in data}
    code=(BASE/'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(code).hexdigest()==CONTROLLER_SHA
    settings={}
    for node in ast.parse(code).body:
        if isinstance(node,ast.Assign):
            for target in node.targets:
                if isinstance(target,ast.Name) and target.id in ('HOST','KEY'):
                    settings[target.id]=ast.literal_eval(node.value)
    source=Path(__file__).with_name('probe_engine_imports_remote.py').read_bytes()
    compile(source,'probe-engine-imports','exec')
    encoded=base64.b64encode(zlib.compress(source,9)).decode()
    launcher='import base64,zlib;exec(zlib.decompress(base64.b64decode('+repr(encoded)+')))'
    receipt=BASE/(task+'-1-receipt.json')
    with receipt.open('x') as handle:
        json.dump({'pid':os.getpid(),'started_unix':time.time(),'kernel_launch_requested':False},handle)
    command=['ssh','-T','-n','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=no',
             '-o','ConnectTimeout=10','-o','ServerAliveInterval=10','-o','ServerAliveCountMax=3',
             '-i',settings['KEY'],'-p','31815',settings['HOST'],'python3 -c '+shlex.quote(launcher)]
    try:
        process=subprocess.run(command,capture_output=True,timeout=600)
        (BASE/(task+'-1.stdout')).write_bytes(process.stdout)
        (BASE/(task+'-1.stderr')).write_bytes(process.stderr)
        result['ssh_exit_code']=process.returncode
        if process.stdout:result['result']=json.loads(process.stdout)
        if process.returncode==0 and result.get('result',{}).get('status')=='ENGINE_IMPORTS_PASSED':
            result['status']='PASS'
    except Exception as error:
        result['error_class']=type(error).__name__
    (BASE/(task+'-1.json')).write_text(json.dumps(result))
    print(json.dumps(result))
    return 0 if result['status']=='PASS' else 1

if __name__=='__main__':raise SystemExit(main())
