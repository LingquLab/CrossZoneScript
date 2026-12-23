"""Green single-card WGS at BS1024, with a final idle check on the selected card."""
from pathlib import Path
import ast,concurrent.futures,hashlib,io,json,os,shlex,subprocess,tarfile,time
HERE=Path(__file__).resolve().parent
operator=os.environ.get('USERNAME') or os.environ.get('USER')
assert operator and all(c.isalnum() or c in '-_' for c in operator)
receipt=json.loads(Path('ep64-132861d-adapter-rebuild2/result.json').read_text(encoding='utf-8'))
assert receipt['ssh_exit']==0 and len(receipt['records'])==1
build=receipt['records'][0];assert build['status']=='PASS'
assert build['binaries']['continuous_bridge.so']['sha256']=='7905470fc15e988a5055537737b9cf7cc61d9b828d14ceafcf7a1568829f96d8'
assert build['binaries']['full5_distributed.o']['sha256']=='bdfa68c7a1127d90dde7678de4fa3a6706b60a0a4f43d14773b178f902c22438'
ssh=Path('C:/Windows/System32/OpenSSH/ssh.exe');key=Path.home()/'.ssh/public_huabei3_fp8.pem'
assert ssh.is_file() and key.is_file()
run_id='wgs-recover-2b900a3-'+time.strftime('%Y%m%d-%H%M%S',time.gmtime())
LOCAL=Path(run_id);LOCAL.mkdir(exist_ok=False)
entry='root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com'
opts=['-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-i',str(key)]
endpoints=[('10.129.108.50',30106),('10.129.105.223',30107),('10.129.111.243',30114),('10.129.104.160',30115),('10.129.107.70',30116),('10.129.106.187',30117),('10.129.111.251',30118),('10.129.104.188',30119),('10.129.110.103',30120),('10.129.104.218',30121),('10.129.105.49',30108),('10.129.108.117',30109),('10.129.104.52',30110),('10.129.107.191',30111),('10.129.110.113',30112),('10.129.110.244',30113)]
def command(worker,remote):
    if worker==0:return [str(ssh),*opts,'-p','32557',entry,remote]
    ip,port=endpoints[worker]
    proxy=subprocess.list2cmdline([str(ssh),*opts,'-p','32557','-W','%h:%p',entry])
    return [str(ssh),*opts,'-o','ProxyCommand='+proxy,'-p',str(port),'root@'+ip,remote]
def query(worker,script,label,timeout=65,input_bytes=None):
    cmd=command(worker,shlex.join(['python3','-c',script]))
    with (LOCAL/(label+'.stdout')).open('wb') as out,(LOCAL/(label+'.stderr')).open('wb') as err:
        try:p=subprocess.run(cmd,input=input_bytes,stdout=out,stderr=err,timeout=timeout)
        except subprocess.TimeoutExpired:return {'worker':worker,'exit_code':'SSH_TIMEOUT','ok':False}
    content=(LOCAL/(label+'.stdout')).read_text(encoding='utf-8',errors='replace')
    return {'worker':worker,'exit_code':p.returncode,'stdout':content,'ok':p.returncode==0}
# Reuse the exact previously verified occupancy parser and job identity guard.
src=Path('runs/ma-clock-4f641ec7-inventory/1/execution/script.py').read_text(encoding='utf-8')
tree=ast.parse(src)
a=next(n for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='command' for t in n.targets))
probe=ast.literal_eval(a.value.args[0].elts[2])

def inventory(workers):
    stamp=str(int(time.time()));rows=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        jobs={pool.submit(query,w,probe,'occupancy-'+stamp+'-w'+str(w)):w for w in workers}
        for f in concurrent.futures.as_completed(jobs):
            w=jobs[f];r=f.result();node=None
            for line in r.get('stdout','').splitlines():
                if '__CLOCK_NODE__' in line:
                    try:node=json.loads(line.split('__CLOCK_NODE__',1)[1])
                    except ValueError:pass
            ok=r['ok'] and node is not None
            row={'worker':w,'ssh_exit':r['exit_code'],'ok':ok,'idle':node.get('idle',[]) if node else [],'busy':node.get('busy',[]) if node else [],'indeterminate':node.get('indeterminate',list(range(8))) if node else list(range(8))}
            if ok:row['hostname']=node.get('hostname')
            row['all_eight_idle']=ok and sorted(row['idle'])==list(range(8)) and not row['busy'] and not row['indeterminate']
            rows.append(row)
    rows.sort(key=lambda r:r['worker'])
    with (LOCAL/'occupancy.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps({'utc':time.time(),'rows':rows})+'\n')
    return rows

full5=json.loads(Path('full5-132861d-20261223-090333/result.json').read_text(encoding='utf-8'))
assert full5['status']=='PASS' and full5['all_own_workers_exited'] and full5['source_revision']==build['revision']
root=build['root']
output=root.split('/repos/')[0]+'/runs/20261223_103832_ma-job-4f641ec7-305a-4eee-9f78-2b663351d044/'+run_id
assert root.endswith('deepgemm-pooled-132861d-4f641ec7')
record=dict(scope='Single-card historical BS1024 WGS 48 blocks, 32G/16W/18S, zero perf inputs and nonzero checks, no D/C',run_id=run_id,output=output,resource_locks_used=False)
def status(label,**kw):
    record.update(status=label,utc=time.time(),**kw)
    (LOCAL/'status.json').write_text(json.dumps(record,indent=2))
def execute(worker,cmd,label,timeout,payload=None):
    with (LOCAL/(label+'.stdout')).open('wb') as o,(LOCAL/(label+'.stderr')).open('wb') as e:
        p=subprocess.run(command(worker,cmd),stdout=o,stderr=e,input=payload,timeout=timeout)
    lines=(LOCAL/(label+'.stdout')).read_text(encoding='utf-8',errors='replace').splitlines()
    data=[json.loads(l.split('__WGS__',1)[1]) for l in lines if '__WGS__' in l]
    record[label]=data[-1] if data else dict(ssh_rc=p.returncode)
    if p.returncode==1 and len(data)==1 and data[0].get('status')=='NO_LAUNCH' and data[0].get('started') is False:
        return False
    assert not p.returncode and len(data)==1 and data[0]['status']=='PASS',label
    return True
try:
    original='wgs-history-2b900a3-20261223-095000'
    hist=json.loads((Path(original)/'result.json').read_text())
    assert hist['status']=='FAIL' and hist['reason']=='split1'
    assert hist['split1']['status']=='NO_LAUNCH' and hist['split1']['started'] is False
    assert hist['single1']['status']=='PASS' and hist['single1']['own_exited']
    assert hist['build']['status']=='PASS' and hist['build']['revision']=='2b900a3e726f60ac988fd75095d6c1ad741ce64e'
    assert Path(hist['output']).name==original
    assert hist['output']==output.rsplit('/',1)[0]+'/'+original
    worker,device,host=hist['worker'],hist['device'],hist['host']
    assert (worker,device)==(12,0)
    stage=(HERE/'stage_resume.py').read_text(encoding='utf-8')
    expected=hashlib.sha256(json.dumps(hist['build'],sort_keys=True).encode()).hexdigest()
    gate=hashlib.sha256(probe.encode()).hexdigest()
    record.update(single1=hist['single1'],build=hist['build'],original=original,paths={'single1':hist['output']+'/single1'})
    status('RESUMING',worker=worker,device=device,host=host)
    labels=['single1','split1','cache1','cursor1','ahead1','ahead2','cursor2','cache2','split2']
    deadline=time.monotonic()+2700
    for mode in labels[1:]:
        attempt=0
        while time.monotonic()<deadline:
            start=time.monotonic()
            row=inventory([worker])[0]
            if row['ok'] and row['hostname']==host and device in row['idle'] and device not in row['busy']+row['indeterminate']:
                attempt+=1
                dest=output+'-'+mode+'-'+str(attempt)
                status('SELECTED',variant=mode,attempt=attempt)
                remote=shlex.join(['python3','-c',stage,hist['output'],dest,host,expected,gate])+' && source /usr/local/Ascend/cann-9.2.2/set_env.sh && '+shlex.join(['python3',dest+'/node.py','run',str(device),str(worker),mode])
                key=mode+'-attempt-'+str(attempt)
                ok=execute(worker,remote,key,520)
                if ok:
                    record[mode]=record.pop(key)
                    record['paths'][mode]=dest+'/'+mode
                    break
            status('WAITING_FOR_IDLE',variant=mode)
            time.sleep(max(0,60-(time.monotonic()-start)))
        else:raise RuntimeError('Historical card unavailable during polling window')
        assert record[mode]['own_exited'] and record[mode]['host']==host
        if mode!='single1':assert record[mode]['z_hashes']==record['split1']['z_hashes']
        status('VALIDATED',variant=mode)
    import sys
    sys.path.insert(0,str(HERE))
    from analyze import describe
    samples={}
    for mode in ('single','split','cache','cursor','ahead'):
        values=[]
        for label in labels:
            if label[:-1]!=mode:continue
            result=record[label]['result']
            assert len(result['kernel_details'])==1
            k=result['kernel_details'][0]
            assert k['core']==['MIX_AIC'] and k['raw_calls']==30 and len(k['formal_durations_us'])==25
            values.extend(k['formal_durations_us'])
        samples[mode]=describe(values)
    gain=samples['split']['mean']-samples['ahead']['mean']
    status('PASS',duration_us=samples,delta_us=gain,meets_target=gain>20.)
except Exception as exc:
    status('FAIL',error=type(exc).__name__,reason=str(exc)[:160])
(LOCAL/'result.json').write_text(json.dumps(record,indent=2))
if record['status']=='PASS':
    record['config']=record['split1']['result']['metadata']
    for label in labels:
        case=record[label]
        case['result'].pop('metadata')
        case['result'].pop('raw_file')
        if label not in ['single1','split1']:
            case['z_matches_split']=case.pop('z_hashes')==record['split1']['z_hashes']
            case.pop('board')
print(json.dumps(record),flush=True)
if record['status']!='PASS':raise SystemExit(1)
