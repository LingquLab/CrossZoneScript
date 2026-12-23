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
run_id='wgs-nz-2b900a3-'+time.strftime('%Y%m%d-%H%M%S',time.gmtime())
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
    import sys
    sys.path.insert(0,str(HERE))
    from analyze import describe
    expected_z=json.loads((HERE/'expected-z.json').read_text())['split']
    hist=json.loads(Path('wgs-recover-2b900a3-20261223-095826/result.json').read_text())
    assert hist['split1']['z_hashes']==expected_z and hist['split1']['own_exited']
    assert hist['build']['revision']=='2b900a3e726f60ac988fd75095d6c1ad741ce64e'
    status('STAGING')
    buf=io.BytesIO()
    with tarfile.open(fileobj=buf,mode='w') as tar:
        for name in ('generate.py','check.hpp','bridge.cpp','build.sh','capture.py','analyze.py','node.py'):
            x=(HERE/name).read_bytes().replace(b'\r\n',b'\n')
            it=tarfile.TarInfo(name);it.size=len(x);tar.addfile(it,io.BytesIO(x))
        tar.add(HERE/'source-2b900a3.tar.gz',arcname='source-2b900a3.tar.gz',recursive=False)
        x=probe.encode();it=tarfile.TarInfo('gate.py');it.size=len(x);tar.addfile(it,io.BytesIO(x))
    stage="""from pathlib import Path
import sys,tarfile,os
assert any('ma-job-4f641ec7-305a-4eee-9f78-2b663351d044' in v for k,v in os.environ.items() if 'JOB' in k)
out=Path(sys.argv[1]);out.mkdir(exist_ok=False)
with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as t:
 for it in t:
  assert it.isfile() and it.name in ('generate.py','check.hpp','bridge.cpp','build.sh','capture.py','analyze.py','node.py','gate.py','source-2b900a3.tar.gz')
  (out/it.name).write_bytes(t.extractfile(it).read())
"""
    remote=shlex.join(['python3','-c',stage,output])+' && '+shlex.join(['python3',output+'/node.py','build',root])
    execute(0,remote,'build',440,buf.getvalue())

    assert record['build']['status']=='PASS'
    assert record['build']['headers_sha256']==hist['build']['headers_sha256']
    expected=hashlib.sha256(json.dumps(record['build'],sort_keys=True).encode()).hexdigest()
    gate=hashlib.sha256(probe.encode()).hexdigest()
    stage=(HERE/'stage_resume.py').read_text()
    labels='split1 cache1 cursor1 ahead1 ahead2 cursor2 cache2 split2'.split()
    record.update(paths={},order=labels,policy='NZ contiguous FP8 producer with L2 one-visit lookahead x current visit scan and G0 dispatcher')
    deadline=time.monotonic()+8900
    last=Path('wgs-cont095826-20261223-103946/result.json')
    ctrl=Path('runs/wgs-history-2b900a3-continue095826/1/execution/execution.json')
    while time.monotonic()<deadline:
        if last.exists() and json.loads(ctrl.read_text())['status']=='EXITED':
            q=json.loads(last.read_text())
            assert q['run_id']==last.parent.name
            assert q['status']=='PASS' or (q['status']=='FAIL' and q.get('reason')=='Card unavailable during test window')
            assert all(q[l]['status']=='PASS' and q[l]['own_exited'] for l in labels if l in q)
            break
        status('WAITING_FOR_PREVIOUS');time.sleep(20)
    else:raise RuntimeError('Previous controller not confirmed exited')
    worker=device=host=None
    for mode in labels:
        attempt=0
        while time.monotonic()<deadline:
            start=time.monotonic()
            rows=inventory(range(16) if worker is None else [worker])
            choices=[(not row['all_eight_idle'],row['worker']!=12,row['worker'],d,row['hostname']) for row in rows if row['ok'] for d in row['idle'] if d not in row['busy']+row['indeterminate'] and (worker is None or (d==device and row['hostname']==host))]
            if choices:
                _,_,worker,device,host=min(choices)
                attempt+=1
                dest=output+'-'+mode+'-'+str(attempt)
                status('SELECTED',variant=mode,attempt=attempt,worker=worker,device=device,host=host)
                remote=shlex.join(['python3','-c',stage,output,dest,host,expected,gate])+' && source /usr/local/Ascend/cann-9.2.2/set_env.sh && '+shlex.join(['python3',dest+'/node.py','run',str(device),str(worker),mode])
                key=mode+'-attempt-'+str(attempt)
                if execute(worker,remote,key,520):
                    record[mode]=record.pop(key)
                    record['paths'][mode]=dest+'/'+mode
                    break
                if mode=='split1':worker=device=host=None
            status('WAITING_FOR_IDLE',variant=mode)
            time.sleep(max(0,60-(time.monotonic()-start)))
        else:raise RuntimeError('Card unavailable during test window')
        case=record[mode];t=case['result'];detail,=t['kernel_details']
        assert case['own_exited'] and case['host']==host and case['idle_at_launch']
        assert case['z_hashes']==expected_z and case['validated_jobs_per_call']==96
        assert case['activation_tiles']==432 and case['free_generation']==4
        assert t['completion_signals_checked']==30 and t['exp_records']==20 and t['final_capture_output_verified']
        assert detail['raw_calls']==30 and detail['core']==['MIX_AIC'] and len(detail['formal_durations_us'])==25
        status('VALIDATED',variant=mode)
    stats={k:describe([x for l in labels if l[:-1]==k for x in record[l]['result']['kernel_details'][0]['formal_durations_us']]) for k in ('split','cache','cursor','ahead')}
    gains={m:stats['split']['mean']-stats[m]['mean'] for m in ('cache','cursor','ahead')}
    status('PASS',duration_us=stats,gains_us=gains,meets_target=gains['ahead']>20)
except Exception as exc:
    status('FAIL',error=type(exc).__name__,reason=str(exc)[:160])
(LOCAL/'result.json').write_text(json.dumps(record,indent=2))
if record['status']!='PASS':raise SystemExit(1)
brief={k:v for k,v in record.items() if k not in labels}
brief.update(windows={},config=record['ahead1']['result']['metadata'],z_hashes=expected_z,board=record['split1']['board'],all_exited=True,all_idle_at_launch=True,all_outputs_verified=True)
for k in labels:
    r=record[k]['result'];t,=r['kernel_details']
    brief['windows'][k]={**t,**{a:r[a] for a in ('metadata_records','raw_sha256','sample_sha256')}}
print(json.dumps(brief))
