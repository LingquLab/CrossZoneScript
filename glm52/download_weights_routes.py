# Copyright (c) 2026 TileXR Project.
# Resume iteration 4 through verified configured-proxy and direct routes inside green.
import ast
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import threading
import time
import urllib.parse
import zlib
from range_download import RangeError, atomic_json, resume_with_retries
from source_check import BASE, CONTROLLER_SHA
from download_routes import DownloadRoutes

TASK = 'glm52-prefill-download-weights'
ITERATION = 5
MANIFEST_SHA = '59a7f5081d976ade82d339b288acdd25047c37e8f5406c0266e13efdaf3ce4f3'
MODEL = '/home/ma-user/work/GLM/models/GLM-5.2-w4a4c8-mxfp4'
DURATION = 172800

def main():
    previous = json.loads((BASE/(TASK+'-4.json')).read_text())
    assert previous['status'] == 'PARTIAL' and not previous['active']
    assert previous['verified_files'] == 18 and previous['verified_bytes'] == 30222589332
    receipt = BASE/(TASK+'-5-receipt.json')
    assert not receipt.exists(), 'inspect existing range task rather than replay'
    manifest = (BASE/'glm52-route-modelscope_api.metadata').read_bytes()
    assert hashlib.sha256(manifest).hexdigest() == MANIFEST_SHA
    entries = [e for e in json.loads(manifest)['Data']['Files'] if e.get('Type') == 'blob']
    assert len(entries) == 112 and sum(e['Size'] for e in entries) == 418824616958
    for entry in entries:
        path = PurePosixPath(entry['Path'])
        assert not path.is_absolute() and '..' not in path.parts
        assert re.fullmatch('[0-9a-f]{40}', entry['Revision'])
        assert re.fullmatch('[0-9a-fA-F]{64}', entry['Sha256']) and entry['Size'] > 0
    code = (BASE/'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(code).hexdigest() == CONTROLLER_SHA
    settings = {}
    for node in ast.parse(code).body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST','KEY'):
                    settings[target.id] = ast.literal_eval(node.value)
    ssh = ['ssh','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o',
           'StrictHostKeyChecking=no','-o','ConnectTimeout=10','-o','ServerAliveInterval=10',
           '-o','ServerAliveCountMax=3','-i',settings['KEY'],'-p','31815',settings['HOST']]
    def command(source, args=()):
        encoded = base64.b64encode(zlib.compress(source.encode(),9)).decode()
        launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode('+repr(encoded)+')))'
        return ssh+['python3 -c '+shlex.quote(launcher)+' '+shlex.join(args)]
    catalog = '''import hashlib,json,pathlib
r=pathlib.Path(MODEL)
body=(r/'deployment-source-manifest.json').read_bytes()
assert hashlib.sha256(body).hexdigest()==MANIFEST_SHA
existing=[]
for e in json.loads(body)['Data']['Files']:
 if e.get('Type')!='blob':continue
 p=r/e['Path']
 if p.exists():
  assert p.is_file() and not p.is_symlink() and p.stat().st_size==e['Size']
  existing.append(e['Path'])
 for suffix in ['.download-f0e03742.partial','.ranges3-f0e03742.partial','.ranges4-f0e03742.partial','.ranges5-f0e03742.partial']:
  assert not p.with_name(p.name+suffix).exists(), 'inspect earlier receiver before replay'
print(json.dumps(existing))
'''
    catalog = 'MODEL='+repr(MODEL)+'\nMANIFEST_SHA='+repr(MANIFEST_SHA)+'\n'+catalog
    probe = subprocess.run(command(catalog),capture_output=True,timeout=90)
    (BASE/'glm52-ranges5-catalog.stderr').write_bytes(probe.stderr)
    assert probe.returncode == 0, 'existing publications or partial receiver require inspection'
    existing = set(json.loads(probe.stdout))
    known = {e['Path']:e for e in entries}
    assert existing <= known.keys()
    assert len(existing) == previous['verified_files']
    assert sum(known[name]['Size'] for name in existing) == previous['verified_bytes']
    cache = BASE/'glm52-weight-cache-3'
    cache.mkdir(exist_ok=True)
    pending = [e for e in entries if e['Path'] not in existing]
    # Iteration 4 is terminal and every failure was an HTTP proxy tunnel rejection.
    assert len(previous['new_verified_names'])==4
    assert all(f['error_class']=='RangeError' and f['category']=='URLError' and f['connection']['tunnel_status']==407 for f in previous['failures'])
    route_proof=json.loads((BASE/'glm52-prefill-proxy407-check-1.json').read_text())
    assert route_proof['task_id']=='glm52-prefill-proxy407-check'
    assert sum(row['status']=='PASS' and row['route']=='direct' for row in route_proof['routes'])==2
    assert sum(row['status']=='PASS' and row['route']=='default' for row in route_proof['routes'])==2
    routes=DownloadRoutes()
    retained=0
    for entry in pending:
        token=hashlib.sha256(entry['Path'].encode()).hexdigest()
        path=cache/(token+'.partial')
        record=cache/(token+'.chunks.json')
        assert path.is_file()==record.is_file(), 'inspect incomplete cache record before replay'
        if path.is_file():
            saved=json.loads(record.read_text())
            assert saved['identity']['name']==entry['Path'] and saved['identity']['sha256']==entry['Sha256'].lower()
            assert saved['identity']['size']==entry['Size'] and saved['identity']['revision']==entry['Revision']
            assert path.stat().st_size<=entry['Size']
            retained+=path.stat().st_size
    capacity=sum(sorted((e['Size'] for e in pending),reverse=True)[:3])
    assert shutil.disk_usage(cache).free+retained>capacity+8*2**30, 'insufficient bounded relay cache'
    started = time.time()
    deadline = time.monotonic()+DURATION
    with receipt.open('x') as handle:
        json.dump({'task_id':TASK,'iteration':ITERATION,'pid':os.getpid(),'started_unix':started,
                   'deadline_unix':started+DURATION,'manifest_sha256':MANIFEST_SHA,
                   'kernel_launch_requested':False},handle)
    state = {'task_id':TASK,'iteration':ITERATION,'status':'RUNNING','kernel_launch_requested':False,
             'expected_files':len(entries),'expected_bytes':sum(e['Size'] for e in entries),
             'verified_files':len(existing),'verified_bytes':sum(known[n]['Size'] for n in existing),
             'reused_prior_verified_files':len(existing),
             'reuse_check':'prior SHA256 publication proof plus unchanged pinned manifest, catalog count and sizes; not a fresh hash scan',
             'retained_cache_file_bytes':retained,'file_workers':3,'range_workers_per_file':4,
             'chunk_bytes':16777216,'active':{},'failures':[], 'network_retries':0, 'new_verified_names':[]}
    statefile = BASE/(TASK+'-5.json')
    lock = threading.Lock()
    stopped = threading.Event()
    def save():
        state['updated_unix'] = time.time()
        state['download_routes']=routes.snapshot()
        atomic_json(statefile,state)
    save()
    receiver = Path(__file__).with_name('receive_ranges_artifact.py').read_text()
    def transfer(entry):
        name = entry['Path']
        if stopped.is_set():return
        token = hashlib.sha256(name.encode()).hexdigest()
        path = cache/(token+'.partial')
        record = cache/(token+'.chunks.json')
        def progress(value):
            with lock:
                state['active'][name] = {'phase':'RANGE_DOWNLOAD',**value}
                save()
        try:
            url = ('https://modelscope.cn/models/Eco-Tech/GLM-5.2-w4a4c8-mxfp4/resolve/'
                   +entry['Revision']+'/'+urllib.parse.quote(name))
            def retry_progress(value):
                with lock:
                    state['network_retries']+=1
                    retained_progress=state['active'].get(name,{})
                    state['active'][name]={**retained_progress,'phase':'NETWORK_BACKOFF',**value}
                    save()
            verified = resume_with_retries(url,entry,path,record,stopped,deadline,progress,retry_progress,
                                           workers=4,request_timeout=60,open_url=routes.open)
            if stopped.is_set():raise RangeError('stopped_before_upload')
            remaining = deadline-time.monotonic()
            if remaining <= 0:raise RangeError('deadline_before_upload')
            with lock:
                state['active'][name] = {'phase':'UPLOAD','bytes':entry['Size']}
                save()
            with path.open('rb') as handle:
                process = subprocess.run(command(receiver,[json.dumps(entry)]),stdin=handle,
                                         capture_output=True,timeout=min(2400,remaining))
            (cache/(token+'.upload.stdout')).write_bytes(process.stdout)
            (cache/(token+'.upload.stderr')).write_bytes(process.stderr)
            assert process.returncode == 0, 'receiver failed; inspect retained file and receiver before retry'
            accepted = json.loads(process.stdout)
            assert accepted['name'] == name and accepted['verified'] is True
            assert accepted['bytes'] == verified['bytes'] and accepted['sha256'] == verified['sha256']
            with lock:
                state['verified_files'] += 1
                state['verified_bytes'] += entry['Size']
                state['new_verified_names'].append(name)
                state['active'].pop(name,None)
                save()
            path.unlink()
            record.unlink()
        except Exception as error:
            stopped.set()
            with lock:
                state['failures'].append({'name':name,'error_class':type(error).__name__,
                                          'category':getattr(error,'category',None),
                                          'http_status':getattr(error,'http_status',None),'connection':getattr(error,'details',{})})
                state['active'].pop(name,None)
                save()
    with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(transfer,pending))
    state['status'] = 'PASS' if state['verified_files']==len(entries) and not state['failures'] else 'PARTIAL'
    state['elapsed_seconds'] = round(time.time()-started,1)
    save()
    print(json.dumps(state))
    return 0 if state['status']=='PASS' else 1

if __name__=='__main__':raise SystemExit(main())
