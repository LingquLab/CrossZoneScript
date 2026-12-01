# Copyright (c) 2026 TileXR Project.
# First actual text-profile configuration, after iteration 1 failed before remote execution.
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

TASK = 'glm52-prefill-text-profile'
ITERATION = 2

def main():
    assert not (BASE/(TASK+'-1-receipt.json')).exists(), 'inspect effects of earlier controller first'
    receipt = BASE/(TASK+'-2-receipt.json')
    assert not receipt.exists(), 'inspect existing controller rather than replay'
    code = (BASE/'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(code).hexdigest() == CONTROLLER_SHA
    settings = {}
    for node in ast.parse(code).body:
        if isinstance(node,ast.Assign):
            for target in node.targets:
                if isinstance(target,ast.Name) and target.id in ('HOST','KEY'):
                    settings[target.id] = ast.literal_eval(node.value)
    remote = Path(__file__).with_name('configure_text_profile_remote.py').read_bytes()
    compile(remote,'text-profile-remote','exec')
    encoded = base64.b64encode(zlib.compress(remote,9)).decode()
    launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode('+repr(encoded)+')))'
    command = ['ssh','-T','-n','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o',
               'StrictHostKeyChecking=no','-o','ConnectTimeout=10','-o','ServerAliveInterval=10',
               '-o','ServerAliveCountMax=3','-i',settings['KEY'],'-p','31815',settings['HOST'],
               'python3 -c '+shlex.quote(launcher)]
    with receipt.open('x') as handle:
        json.dump({'task_id':TASK,'iteration':ITERATION,'pid':os.getpid(),
                   'started_unix':time.time(),'kernel_launch_requested':False},handle)
    result = {'task_id':TASK,'iteration':ITERATION,'port':31815,
              'kernel_launch_requested':False,'status':'FAIL'}
    try:
        process = subprocess.run(command,capture_output=True,timeout=1500)
        (BASE/(TASK+'-2.stdout')).write_bytes(process.stdout)
        (BASE/(TASK+'-2.stderr')).write_bytes(process.stderr)
        result['ssh_exit_code'] = process.returncode
        if process.stdout:
            result['result'] = json.loads(process.stdout)
        if process.returncode==0 and result.get('result',{}).get('status')=='TEXT_PREFILL_DEPENDENCIES_CONFIGURED':
            result['status'] = 'PASS'
    except Exception as error:
        result['error_class'] = type(error).__name__
    (BASE/(TASK+'-2.json')).write_text(json.dumps(result))
    print(json.dumps(result))
    return 0 if result['status']=='PASS' else 1

if __name__=='__main__':raise SystemExit(main())
