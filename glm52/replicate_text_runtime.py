# Copyright (c) 2026 TileXR Project.
# Relay only verified runtime artifacts inside green and prepare the second TP16 node.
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
    task='glm52-prefill-second-runtime'
    receipt=BASE/(task+'-1-receipt.json')
    assert not receipt.exists(), 'inspect previous runtime replication before replay'
    code=(BASE/'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(code).hexdigest()==CONTROLLER_SHA
    settings={}
    for node in ast.parse(code).body:
        if isinstance(node,ast.Assign):
            for target in node.targets:
                if isinstance(target,ast.Name) and target.id in ('HOST','KEY'):
                    settings[target.id]=ast.literal_eval(node.value)
    def ssh(port,source,args=()):
        encoded=base64.b64encode(zlib.compress(source.encode(),9)).decode()
        launcher='import base64,zlib;exec(zlib.decompress(base64.b64decode('+repr(encoded)+')))'
        return ['ssh','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=no',
                '-o','ConnectTimeout=10','-o','ServerAliveInterval=10','-o','ServerAliveCountMax=3',
                '-i',settings['KEY'],'-p',str(port),settings['HOST'],
                'python3 -c '+shlex.quote(launcher)+' '+shlex.join(args)]
    result={'task_id':task,'iteration':1,'kernel_launch_requested':False,'status':'FAIL','phase':'export-validated-runtime'}
    state=BASE/(task+'-1.json')
    def save():state.write_text(json.dumps(result))
    def run_remote(port,name,args=(),timeout=120):
        source=Path(__file__).with_name(name+'.py').read_text()
        compile(source,name,'exec')
        process=subprocess.run(ssh(port,source,args),capture_output=True,timeout=timeout)
        (BASE/(task+'-'+name+'.stdout')).write_bytes(process.stdout)
        (BASE/(task+'-'+name+'.stderr')).write_bytes(process.stderr)
        data=json.loads(process.stdout) if process.stdout else {'status':'UNKNOWN'}
        result[name]={'ssh_exit_code':process.returncode,'result':data}
        save()
        assert process.returncode==0
        return data
    with receipt.open('x') as handle:
        json.dump({'pid':os.getpid(),'started_unix':time.time(),'kernel_launch_requested':False},handle)
    sender=receiver=None
    try:
        save()
        exported=run_remote(31815,'export_text_runtime_remote')
        assert exported['status']=='PASS' and exported['bytes']<40000000
        result['phase']='relay-runtime-inside-green'
        save()
        source='''import hashlib,pathlib,sys
path=pathlib.Path(ARCHIVE)
assert path.stat().st_size==SIZE and hashlib.sha256(path.read_bytes()).hexdigest()==SHA
with path.open('rb') as handle:
 for block in iter(lambda:handle.read(1048576),b''):sys.stdout.buffer.write(block)
sys.stdout.buffer.flush()
'''.replace('ARCHIVE',repr(exported['archive'])).replace('SIZE',str(exported['bytes'])).replace('SHA',repr(exported['sha256']))
        destination='''import hashlib,json,os,pathlib,sys
root=pathlib.Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
target=root/'runtime-replica-1.tar'
partial=root/'runtime-replica-1.tar.partial'
assert not target.exists() and not partial.exists()
count=0
digest=hashlib.sha256()
with partial.open('xb') as handle:
 while count<SIZE:
  block=sys.stdin.buffer.read(min(1048576,SIZE-count))
  assert block
  handle.write(block);count+=len(block);digest.update(block)
 assert not sys.stdin.buffer.read(1)
 handle.flush();os.fsync(handle.fileno())
assert count==SIZE and digest.hexdigest()==SHA
os.link(partial,target)
partial.unlink()
print(json.dumps({'verified':True,'bytes':count,'sha256':digest.hexdigest()}))
'''.replace('SIZE',str(exported['bytes'])).replace('SHA',repr(exported['sha256']))
        with (BASE/(task+'-sender.stderr')).open('wb') as first,(BASE/(task+'-receiver.stderr')).open('wb') as second:
            sender=subprocess.Popen(ssh(31815,source),stdout=subprocess.PIPE,stderr=first)
            receiver=subprocess.Popen(ssh(31414,destination),stdin=sender.stdout,stdout=subprocess.PIPE,stderr=second)
            sender.stdout.close()
            received,_=receiver.communicate(timeout=600)
            sender_exit=sender.wait(timeout=30)
            result['relay']={'sender_exit':sender_exit,'receiver_exit':receiver.returncode}
            assert sender_exit==0 and receiver.returncode==0
            proof=json.loads(received)
            assert proof['verified'] and proof['sha256']==exported['sha256'] and proof['bytes']==exported['bytes']
            result['relay'].update(proof)
        result['phase']='install-second-runtime'
        save()
        installed=run_remote(31414,'replicate_text_runtime_remote',[json.dumps(proof)],timeout=2100)
        assert installed['status']=='TEXT_PREFILL_DEPENDENCIES_CONFIGURED'
        result['phase']='probe-second-runtime-imports'
        save()
        imports=run_remote(31414,'probe_engine_imports_remote',timeout=600)
        assert imports['status']=='ENGINE_IMPORTS_PASSED'
        result['status']='PASS'
        result['phase']='finished'
    except Exception as error:
        result['error_class']=type(error).__name__
    finally:
        for process in [receiver,sender]:
            if process is not None and process.poll() is None:
                process.terminate()
                try:process.wait(timeout=5)
                except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
    progress=BASE/'glm52-prefill-download-weights-3.json'
    if progress.is_file():
        data=json.loads(progress.read_text())
        result['weight_download']={key:data[key] for key in ['status','verified_files','verified_bytes','expected_bytes','active','failures','updated_unix'] if key in data}
    save()
    print(json.dumps(result))
    return 0 if result['status']=='PASS' else 1

if __name__=='__main__':raise SystemExit(main())
