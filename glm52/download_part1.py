# Copyright (c) 2026 TileXR Project.
# Green relay with bounded caches: user part 1 only, plus missing auxiliary model files.
import ast
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import threading
import time
import urllib.parse
import zlib
from choose_upload_host import select_upload_host
from download_routes import DownloadRoutes
from part1_scope import owned_entries,shard_number
from range_download import RangeError,atomic_json,resume_with_retries
from source_check import BASE,CONTROLLER_SHA

TASK='glm52-prefill-download-weights'
ITERATION=8
MODEL_MANIFEST_SHA='59a7f5081d976ade82d339b288acdd25047c37e8f5406c0266e13efdaf3ce4f3'
PLAN_ID='fc58ae2e41d156a76ddfdf07ddb5ec0a05ec0a0cd09c2685a1c0101ac2b7238b'

def main():
    receipt=BASE/(TASK+'-8-receipt.json')
    assert not receipt.exists(), 'inspect earlier part1 controller before replay'
    plan=json.loads(Path(__file__).with_name('share_download_plan.json').read_text())
    assert plan['plan_id']==PLAN_ID and plan['groups']['1']==list(range(44,63))
    query="$p=@(Get-CimInstance Win32_Process | Where-Object { ($_.Name -like 'python*.exe') -and ($_.CommandLine -like '*download_weights_resume_hosts.py*') -and ($_.CommandLine -like '*f0e03742-61af-4968-8255-dd9e999ca12e*') } | ForEach-Object { $_.ProcessId }); ConvertTo-Json -InputObject $p -Compress"
    process=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',query],capture_output=True,text=True,timeout=20)
    assert process.returncode==0 and json.loads(process.stdout)==[], 'old full-model controller still active'
    body=(BASE/'glm52-route-modelscope_api.metadata').read_bytes()
    assert hashlib.sha256(body).hexdigest()==MODEL_MANIFEST_SHA
    entries=[entry for entry in json.loads(body)['Data']['Files'] if entry.get('Type')=='blob']
    owned=owned_entries(entries,plan['groups']['1'])
    assert len(owned)==32 and sum(shard_number(entry['Path']) is not None for entry in owned)==19
    known={entry['Path']:entry for entry in owned}
    source=(BASE/'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(source).hexdigest()==CONTROLLER_SHA
    settings={}
    for node in ast.parse(source).body:
        if isinstance(node,ast.Assign):
            for target in node.targets:
                if isinstance(target,ast.Name) and target.id in ('HOST','KEY'):
                    settings[target.id]=ast.literal_eval(node.value)
    upload_port=31815
    def command(code,args=(),*,port=None):
        encoded=base64.b64encode(zlib.compress(code.encode(),9)).decode()
        launcher='import base64,zlib;exec(zlib.decompress(base64.b64decode('+repr(encoded)+')))'
        return ['ssh','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=no',
                '-o','ConnectTimeout=30','-o','ServerAliveInterval=10','-o','ServerAliveCountMax=3',
                '-i',settings['KEY'],'-p',str(upload_port if port is None else port),settings['HOST'],
                'python3 -c '+shlex.quote(launcher)+' '+shlex.join(args)]
    preflight={'task_id':TASK,'iteration':ITERATION,'phase':'verify-old-task-stopped-and-shared-files',
               'assigned_shards':plan['groups']['1'],'kernel_launch_requested':False,'checks':[]}
    def record_probe(item):
        preflight['checks'].append(item);preflight['updated_unix']=time.time()
        atomic_json(BASE/'glm52-download8-preflight.json',preflight)
    probe_code=Path(__file__).with_name('inspect_part1_remote.py').read_text()
    def probe(port):
        process=subprocess.run(command(probe_code,[json.dumps(list(known))],port=port),capture_output=True,timeout=120)
        (BASE/('glm52-part1-probe-'+str(port)+'.stdout')).write_bytes(process.stdout)
        (BASE/('glm52-part1-probe-'+str(port)+'.stderr')).write_bytes(process.stderr)
        return {'returncode':process.returncode,'stdout':process.stdout}
    upload_port,observed=select_upload_host(probe,on_result=record_probe)
    native=json.loads(observed['stdout'])
    existing=set(native['existing'])
    assert existing<=known.keys()
    pending=[entry for entry in owned if entry['Path'] not in existing]
    cache=BASE/'glm52-weight-cache-3';cache.mkdir(exist_ok=True)
    retained=0
    for entry in pending:
        token=hashlib.sha256(entry['Path'].encode()).hexdigest()
        path=cache/(token+'.partial');record=cache/(token+'.chunks.json')
        assert path.is_file()==record.is_file(), 'inspect interrupted cache initialization before replay'
        if path.is_file():
            saved=json.loads(record.read_text())
            assert saved['identity']['name']==entry['Path'] and saved['identity']['sha256']==entry['Sha256'].lower()
            assert saved['identity']['revision']==entry['Revision'] and saved['identity']['size']==entry['Size']
            assert path.stat().st_size<=entry['Size']
            retained+=path.stat().st_size
    required=sum(sorted((entry['Size'] for entry in pending),reverse=True)[:3])
    assert shutil.disk_usage(cache).free+retained>required+4*2**30, 'insufficient bounded relay cache'
    started=time.time();deadline=time.monotonic()+172800
    with receipt.open('x') as handle:
        json.dump({'task_id':TASK,'iteration':ITERATION,'pid':os.getpid(),'started_unix':started,
                   'deadline_unix':started+172800,'plan_id':PLAN_ID,'upload_port':upload_port,
                   'kernel_launch_requested':False},handle)
    state={'task_id':TASK,'iteration':ITERATION,'status':'RUNNING','scope':'part1 shards 44..62 plus auxiliary files',
           'plan_id':PLAN_ID,'assigned_shards':plan['groups']['1'],'upload_port':upload_port,
           'kernel_launch_requested':False,'model_expected_files':112,'expected_files':len(owned),
           'expected_bytes':sum(entry['Size'] for entry in owned),'expected_main_files':19,
           'verified_files':len(existing),'verified_main_files':sum(shard_number(name) is not None for name in existing),
           'verified_bytes':sum(known[name]['Size'] for name in existing),'reused_publications':sorted(existing),
           'active':{},'failures':[],'network_retries':0,'new_verified_names':[]}
    statefile=BASE/(TASK+'-8.json');lock=threading.Lock();stop=threading.Event();routes=DownloadRoutes()
    def save():
        state['updated_unix']=time.time();state['download_routes']=routes.snapshot();atomic_json(statefile,state)
    save()
    receiver=Path(__file__).with_name('receive_part1_artifact.py').read_text()
    def transfer(entry):
        name=entry['Path']
        if stop.is_set():return
        token=hashlib.sha256(name.encode()).hexdigest()
        path=cache/(token+'.partial');record=cache/(token+'.chunks.json')
        def progress(value):
            with lock:state['active'][name]={'phase':'DOWNLOAD',**value};save()
        def retry(value):
            with lock:
                state['network_retries']+=1
                state['active'][name]={**state['active'].get(name,{}),'phase':'NETWORK_BACKOFF',**value};save()
        try:
            url='https://modelscope.cn/models/Eco-Tech/GLM-5.2-w4a4c8-mxfp4/resolve/'+entry['Revision']+'/'+urllib.parse.quote(name)
            verified=resume_with_retries(url,entry,path,record,stop,deadline,progress,retry,
                                         workers=4,request_timeout=60,open_url=routes.open)
            if stop.is_set():raise RangeError('stopped_before_upload')
            resume={};old=native['partials'].get(name);offset=old['bytes'] if old else 0
            if old:
                prefix=hashlib.sha256()
                with path.open('rb') as handle:
                    count=0
                    while count<offset:
                        block=handle.read(min(8388608,offset-count));assert block
                        count+=len(block);prefix.update(block)
                resume={'offset':offset,'prefix_sha256':prefix.hexdigest(),'existing_suffix':old['suffix']}
            with lock:state['active'][name]={'phase':'UPLOAD','bytes':entry['Size'],'resumed_upload_bytes':offset};save()
            remaining=deadline-time.monotonic()
            assert remaining>0
            with path.open('rb') as handle:
                handle.seek(offset)
                process=subprocess.run(command(receiver,[json.dumps({'entry':entry,'resume':resume})]),
                                       stdin=handle,capture_output=True,timeout=min(2400,remaining))
            (cache/(token+'.part1-upload.stdout')).write_bytes(process.stdout)
            (cache/(token+'.part1-upload.stderr')).write_bytes(process.stderr)
            assert process.returncode==0, 'inspect interrupted upload before retry'
            accepted=json.loads(process.stdout)
            assert accepted['verified'] is True and accepted['name']==name
            assert accepted['bytes']==verified['bytes'] and accepted['sha256']==verified['sha256']
            with lock:
                state['verified_files']+=1;state['verified_bytes']+=entry['Size']
                state['verified_main_files']+=shard_number(name) is not None
                state['new_verified_names'].append(name);state['active'].pop(name,None);save()
            path.unlink();record.unlink()
        except Exception as error:
            stop.set()
            with lock:
                state['failures'].append({'name':name,'error_class':type(error).__name__,
                                          'category':getattr(error,'category',None),'connection':getattr(error,'details',{})})
                state['active'].pop(name,None);save()
    with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(transfer,pending))
    state['status']='PASS' if state['verified_files']==len(owned) and not state['failures'] else 'PARTIAL'
    state['completion_meaning']='user part1 and auxiliary files only; helper parts 2 and 3 remain separate'
    state['elapsed_seconds']=round(time.time()-started,1);save();print(json.dumps(state))
    return 0 if state['status']=='PASS' else 1

if __name__=='__main__':raise SystemExit(main())
