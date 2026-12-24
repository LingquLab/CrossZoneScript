"""App-scoped profiling of hash-verified retained binaries; no source rebuild."""
import csv
import hashlib
import json
import math
import os
import pathlib
import re
import shlex
import signal
import socket
import sqlite3
import statistics
import struct
import subprocess
import time
import traceback

ROOT=pathlib.Path('/home/ma-user/work/h30059441/runs/a5-sdma-smallpacket-20261221')
P=ROOT/'msprof-512b-20261224'/'P1-31537'
CANN=pathlib.Path('/usr/local/Ascend/cann-9.2.T550')
MSPROF=CANN/'tools/profiler/bin/msprof'
CASES={
    'a32':dict(directory='rr32-51200-5c5de1f2',kind='rr32',workers=32,channels=32,bytes=512,count=1600,
        host_sha='9c97dcf37be7826574d803ff558260982a1bd70994121beeec48fc4bfb5c26c6',
        kernel_sha='3b7bd0e079a1b6f410e1a8bb2dd3f3964da0a25332094019c066255082b15bb7'),
    'b8':dict(directory='rr32-51200-5c5de1f2',kind='rr32',workers=8,channels=32,bytes=512,count=1600,
        host_sha='9c97dcf37be7826574d803ff558260982a1bd70994121beeec48fc4bfb5c26c6',
        kernel_sha='3b7bd0e079a1b6f410e1a8bb2dd3f3964da0a25332094019c066255082b15bb7'),
    'c8ch':dict(directory='fourstage-20261222',kind='batch',workers=8,channels=8,bytes=512,count=2540,
        host_sha='309e1cd3c17b068417a0127b1935954efb78584a9e5d9dcdfe70b27f8c331590',
        kernel_sha='e0dd0e69a080158499735416e6f3b7aab109f82f629c571b4f21a8cba3041e53'),
    'd4k':dict(directory='payload-sweep-200k-31537',kind='batch',workers=32,channels=32,bytes=4096,count=6250,
        host_sha='16d6f6955b1bd79958500b5b7788556ce56f5a414043e2858ea527689f224406',
        kernel_sha='424d1fed28f64ac635d329437de0ef4f34d61fa35a4a8c02d1c873ba0dac8da3'),
}

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,a):p.write_text(json.dumps(a,indent=2,ensure_ascii=True)+'\n')
def load(p):return json.loads(p.read_text())

def live():
    rows=[]
    for proc in pathlib.Path('/proc').iterdir():
        if not proc.name.isdigit():continue
        try:
            cwd=(proc/'cwd').resolve()
            if cwd!=P and P not in cwd.parents:continue
            cmd=(proc/'cmdline').read_bytes().decode(errors='replace').replace('\0',' ')
            if 'msprof' in cmd or '/host ' in cmd:rows.append(dict(pid=int(proc.name),command=cmd[:250]))
        except OSError:pass
    return rows

def gate(tag,inventory):
    start=time.time();r=subprocess.run(['npu-smi','info'],capture_output=True,timeout=25)
    name='gate-%d'%time.time_ns()
    (P/(name+'.stdout.log')).write_bytes(r.stdout);(P/(name+'.stderr.log')).write_bytes(r.stderr)
    g=inventory(r.stdout.decode(errors='replace'),r.returncode)
    g.update(query_started_epoch=start,query_completed_epoch=time.time(),probe_exit_rc=r.returncode,
        pending_case=tag,port=31537,hostname=socket.gethostname(),
        stdout_file=name+'.stdout.log',stderr_file=name+'.stderr.log',
        stdout_sha256=sha(P/(name+'.stdout.log')),stderr_sha256=sha(P/(name+'.stderr.log')))
    save(P/(name+'.json'),g)
    print(json.dumps(dict(gate_snapshot=name+'.json',selected_device=1,selected_state=g['selected_state'],
        idle_devices=g['idle_devices'],indeterminate_devices=g['indeterminate_devices'],
        process_counts=[len(x['processes']) for x in g['cards']])),flush=True)
    if g['selected_state']!='idle':
        a=dict(state='WAITING_BUSY_OR_INDETERMINATE',pending_case=tag,next_check_epoch=time.time()+300,
            gate_snapshot=name+'.json',no_device_task_launched_for_pending_case=True)
        save(P/'wait-state.json',a);print(json.dumps(a),flush=True);return None
    return name+'.json'

def validate_rr(q,c):
    a=load(q/'app.result.json')
    expected=dict(total_requests=51200,channels=32,requests_per_channel=1600,bytes=512,stride=4096,
        batch_total_sqes=128,window=2,warm_workers=1,main_workers=c['workers'],device=1,
        expected_total_sqes=51616,expected_doorbells=416)
    assert all(a[k]==v for k,v in expected.items()),'RR workload mismatch'
    flags=('correct','outputs_separately_prefilled_ff','warm_gate_passed_before_main','queues_correct',
        'inactive_samples_unchanged','request_array_unchanged','source_unchanged','workspace_contract_correct',
        'full_payload_and_guards_correct','physical_inflight_not_measured')
    assert all(a[k] is True for k in flags) and a['mismatches']==0
    fields='start end filled drain status begin count worker posted retired peak reserved'.split()
    samples={}
    for phase,n in (('warm',1),('main',c['workers'])):
        raw=(q/('app.'+phase+'.raw')).read_bytes();assert len(raw)==2048
        assert raw[n*64:]==b'\xff'*((32-n)*64)
        rows=[dict(zip(fields,v)) for v in struct.iter_unpack('<4Q8I',raw[:n*64])]
        for i,r in enumerate(rows):
            assert r['worker']==i and r['begin']==i*(32//n) and r['count']==32//n
            assert r['status']==r['reserved']==0 and 0<r['start']<r['end']
            if phase=='main':assert r['posted']==r['retired']==13*(32//n) and r['peak']==2*(32//n)
        samples[phase]=rows
    qs=load(q/'app.queues.json');assert len(qs)==32
    for i,z in enumerate(qs):
        assert z['channel']==i and z['depth']==2049 and z['outstanding']==0
        assert z['final_head']==z['final_tail']==(z['initial_tail']+1613)%z['depth']
        assert z['final_task_id']==(z['initial_task_id']+1613)&65535
        gen=z['initial_generation']
        for _ in range(13):gen=((gen+1)&0xffffffff) or 1
        assert z['final_generation']==gen
    a['raw_samples_revalidated']=True
    return a

def validate_app(q,c,prefix='app',logname='capture.stdout.log',persist=True):
    if c['kind']=='rr32':return validate_rr(q,c)
    records=[]
    for line in (q/logname).read_text(errors='replace').splitlines():
        try:r=json.loads(line)
        except ValueError:continue
        if isinstance(r,dict):records.append(r)
    results=[r for r in records if r.get('direction')=='HBM_TO_HBM']
    assert len(results)==1,'Ambiguous generic Host summary'
    a=results[0];n=c['channels'];count=c['count'];batches=(count+126)//127;sqes=count+batches
    expected=dict(device=1,cores_and_channels=n,actual_AIV=c['workers'],initialized_channels=48,
        requests_per_channel=count,total_requests=n*count,bytes=c['bytes'],
        stride=32768 if c['bytes']==4096 else 4096,mode=1,batch_total_sqes=128,
        batch_data_capacity=127,window=2,warm_workers=1,warm_use_range=0,
        expected_total_sqes=n*sqes,expected_doorbells=n*batches,mismatched_payload_or_guard_bytes=0)
    assert all(a[k]==v for k,v in expected.items()),'Generic workload mismatch'
    for k in ('warm_full_coverage_no_overlap','prewarm_queue_workspace_unchanged',
        'unique_destination_per_request','scratch_zero_initialized','reserved_all_zero',
        'request_array_unchanged','correct'):assert a[k] is True,k
    resources=[r for r in records if r.get('resource_query') is True]
    assert len(resources)==1
    resource=resources[0]
    assert resource['vector_core_query_rc']==resource['vector_limit_query_rc']==0
    assert resource['requested_AIV']==n<=min(resource['vector_cores'],resource['vector_core_limit'])
    queues=[r for r in records if 'queue_channel' in r]
    assert len(queues)==n
    raw=(q/(prefix+'.raw')).read_bytes();assert len(raw)==n*128
    samples=list(struct.iter_unpack('<16Q',raw));starts=[];ends=[]
    for i,(r,z) in enumerate(zip(samples,queues)):
        assert r[1]==i and r[0]==r[4]==r[9]==0 and r[2]<r[3] and r[2]>0
        assert r[10]==count and not any(r[11:])
        assert z['queue_channel']==i and z['tail_contract_correct'] is True
        assert z['depth']==r[5]==2049 and z['sq_base_mod4096']==0
        assert z['initial_tail']==r[6] and z['expected_sqes']==sqes
        tail=(r[6]+sqes)%r[5]
        assert z['final_tail']==z['final_head']==r[7]==r[8]==tail
        assert z['final_outstanding']==0
        starts.append(r[2]);ends.append(r[3])
    assert a['global_ticks']==max(ends)-min(starts)
    warm_raw=(q/(prefix+'.warm.raw')).read_bytes();assert len(warm_raw)==128
    w=struct.unpack('<16Q',warm_raw)
    assert w[0]==0 and 0<w[1]<w[2] and w[3]==w[6]==n and w[4]==w[5]==0 and not any(w[7:])
    assert a['prewarm_global_ticks']==w[2]-w[1]
    for k in ('warm_event_ms','bench_event_ms','inclusive_event_ms'):assert math.isfinite(a[k]) and a[k]>0
    a.update(resource=resource,queues=queues,raw_samples_revalidated=True,
        summary_origin='Single Host JSON stdout record; independently checked against raw and queue records',
        stdout_sha256=sha(q/logname))
    if persist:save(q/'app.result.json',a)
    return a

def analyze(q):
    files=[];csvs=[];dbs=[];timelines=[]
    for f in sorted((q/'profile').rglob('*')):
        if not f.is_file():continue
        rel=str(f.relative_to(q));files.append(dict(path=rel,bytes=f.stat().st_size))
        if f.suffix.lower()=='.csv':
            with f.open(encoding='utf-8-sig',errors='replace',newline='') as stream:
                reader=csv.DictReader(stream);columns=reader.fieldnames or [];count=0;selected=[];names=[]
                for row in reader:
                    count+=1
                    if count>200000:break
                    label=' '.join(str(v) for k,v in row.items() if k and re.search('name|type',k,re.I))
                    if label and label not in names and len(names)<8:names.append(label[:180])
                    if re.search(r'rr32_main|rr32_warm|sdma|batch',label,re.I) and len(selected)<8:
                        selected.append({k:v for k,v in row.items() if k and (re.search(r'name|type|task|stream|duration|start|end|time|pipe|scalar|mte|wait|util|ratio|cycle',k,re.I))})
                csvs.append(dict(path=rel,columns=columns,rows=count,labels=names,selected_rows=selected))
        elif f.suffix.lower() in ('.db','.sqlite','.sqlite3'):
            try:
                db=sqlite3.connect('file:'+str(f)+'?mode=ro',uri=True)
                tables=[]
                for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                    safe='"'+name.replace('"','""')+'"'
                    cols=[x[1] for x in db.execute('PRAGMA table_info('+safe+')')]
                    tables.append(dict(name=name,columns=cols))
                db.close();dbs.append(dict(path=rel,tables=tables))
            except sqlite3.Error as e:dbs.append(dict(path=rel,error=str(e)))
        elif f.suffix.lower()=='.json' and f.stat().st_size<30*1024*1024:
            try:
                j=load(f);events=j.get('traceEvents',[]) if isinstance(j,dict) else j
                if isinstance(events,list):
                    categories={};names=[];matched=[]
                    for event in events:
                        if not isinstance(event,dict):continue
                        cat=str(event.get('cat',''));categories[cat]=categories.get(cat,0)+1
                        name=str(event.get('name',''))
                        if re.search(r'rr32|sdma|acsq|stars|ai.?core|ai.?vector',name,re.I) and name not in names and len(names)<30:names.append(name)
                        if re.search(r'rr32_main|rr32_warm',name,re.I) and len(matched)<8:
                            matched.append({k:v for k,v in event.items() if k in ('name','cat','ts','dur','pid','tid','args')})
                    if events:timelines.append(dict(path=rel,event_count=len(events),categories=categories,
                        candidate_names=names,matched_kernel_events=matched))
            except (ValueError,OSError):pass
    a=dict(file_inventory=files,csv_tables=csvs,sqlite_tables=dbs,timelines=timelines,
        profile_timings_not_baseline=True)
    save(q/'EXPORT_SCHEMA_AND_CANDIDATES.json',a)
    return a

def hardware_inspect(q):
    schemas=load(q/'EXPORT_SCHEMA_AND_CANDIDATES.json')
    relevant=[]
    for item in schemas['csv_tables']:
        if not re.search(r'op_summary|op_statistic|ai.?core|aiv|stars|sdma|task_time',item['path'],re.I):continue
        f=q/item['path']
        with f.open(encoding='utf-8-sig',errors='replace',newline='') as stream:
            reader=csv.DictReader(stream);rows=[];names={}
            for row in reader:
                label=' '.join(str(v) for k,v in row.items() if k and re.search('name|type',k,re.I))
                names[label]=names.get(label,0)+1
                if len(rows)<8 and not re.search(r'^SDMA_SQE$|SDMA_SQE ',label):rows.append(row)
        relevant.append(dict(path=item['path'],columns=item['columns'],labels=names,non_sdma_rows=rows))
        if len(relevant)>=4:break
    dbs=[]
    for item in schemas['sqlite_tables']:
        if not re.search(r'ai_core|aiv|stars|hwts|task|runtime|step_trace',item['path'],re.I):continue
        f=q/item['path'];db=sqlite3.connect('file:'+str(f)+'?mode=ro',uri=True);db.row_factory=sqlite3.Row
        tables=[]
        for table in item.get('tables',[]):
            name=table['name'];safe='"'+name.replace('"','""')+'"'
            count=db.execute('SELECT count(*) FROM '+safe).fetchone()[0]
            rows=[]
            if re.search(r'ge_summary|ai_core_metrics|task_time|AscendTask|aiv',name,re.I):
                for row in db.execute('SELECT * FROM '+safe+' LIMIT 5'):
                    rows.append({k:(dict(blob_bytes=len(v)) if isinstance(v,bytes) else v) for k,v in dict(row).items()})
            tables.append(dict(name=name,columns=table['columns'],rows=count,first_rows=rows))
        db.close();dbs.append(dict(path=item['path'],tables=tables))
        if len(dbs)>=6:break
    chosen=next((x for x in schemas['timelines'] if '/msprof_' in x['path']),None)
    summary=None
    if chosen:
        data=load(q/chosen['path']);events=data.get('traceEvents',[]) if isinstance(data,dict) else data
        meta=[];counts={};samples={};sdma=[]
        for event in events:
            if not isinstance(event,dict):continue
            name=str(event.get('name',''));phase=event.get('ph')
            if phase=='M' and name in ('process_name','thread_name'):
                args=event.get('args',{})
                if len(meta)<100:meta.append(dict(pid=event.get('pid'),tid=event.get('tid'),kind=name,args=args))
            if phase=='X':
                counts[name]=counts.get(name,0)+1
                if name not in samples and len(samples)<25:samples[name]=event
            if name=='SDMA_SQE':sdma.append(event)
        selected=sdma[:2]+sdma[-2:]
        summary=dict(path=chosen['path'],metadata=meta[:65],duration_event_name_counts=dict(sorted(counts.items(),key=lambda x:-x[1])[:30]),
            first_duration_event_per_name=list(samples.values())[:12],sdma_event_count=len(sdma),sdma_first_last=selected)
    warnings=[]
    for f in [q/'capture.stdout.log',q/'capture.stderr.log',*sorted((q/'profile').rglob('*.log'))]:
        if not f.is_file() or f.stat().st_size>4*1024*1024:continue
        for s in f.read_text(errors='replace').splitlines():
            if re.search(r'lost|drop|unsupported|permission|warn|error',s,re.I) and len(warnings)<12:
                warnings.append(dict(file=str(f.relative_to(q)),line=s[:350]))
    a=dict(read_only=True,no_device_work_launched=True,csv_summaries=relevant,hardware_databases=dbs,
        timeline_summary=summary,bounded_warnings=warnings,
        all_csv_schema_index=[dict(path=x['path'],columns=x['columns']) for x in schemas['csv_tables']
            if re.search(r'op_summary|op_statistic|sdma|stars|aiv',x['path'],re.I)])
    save(q/'HARDWARE_DEEP_INSPECTION.json',a)
    exported=dict(a)
    for item in exported['csv_summaries']:item['non_sdma_rows']=item['non_sdma_rows'][:3]
    for database in exported['hardware_databases']:
        for table in database['tables']:table['first_rows']=table['first_rows'][:2]
    if exported['timeline_summary']:
        exported['timeline_summary']['metadata']=exported['timeline_summary']['metadata'][:30]
        exported['timeline_summary']['first_duration_event_per_name']=exported['timeline_summary']['first_duration_event_per_name'][:8]
    encoded=json.dumps(exported,ensure_ascii=True)
    assert len(encoded.encode())<48000,'Select a smaller offline inspection export; full analysis is retained'
    print(encoded,flush=True)

def attribution(q,emit=True):
    schema=load(q/'EXPORT_SCHEMA_AND_CANDIDATES.json')
    dbfile=next(q/x['path'] for x in schema['sqlite_tables'] if x['path'].endswith('ai_core_op_summary.db'))
    db=sqlite3.connect('file:'+str(dbfile)+'?mode=ro',uri=True);db.row_factory=sqlite3.Row
    metadata=[dict(r) for r in db.execute('SELECT * FROM ge_summary')]
    kernels=[x for x in metadata if x['task_type'] in ('AI_VECTOR_CORE','MIX_AIC','MIX_AIV')]
    workers=load(q/'capture.command.json')['configuration']['workers']
    mains=[x for x in kernels if 'warm' not in x['op_name'].lower() and x['block_num']==workers]
    warms=[x for x in kernels if 'warm' in x['op_name'].lower()]
    assert len(mains)==len(warms)==1,'Ambiguous kernel metadata'
    main=mains[0];warm=warms[0]
    def metric(task):
        rows=[dict(r) for r in db.execute('SELECT * FROM ai_core_metrics WHERE task_id=? AND stream_id=? AND core_type=1',
            (task['task_id'],task['stream_id']))]
        return rows[0] if len(rows)==1 else None
    pmu=metric(main);warm_pmu=metric(warm)
    main_task=[dict(r) for r in db.execute('SELECT * FROM task_time WHERE task_id=? AND stream_id=?',
        (main['task_id'],main['stream_id']))];db.close()
    tracefile=next(q/x['path'] for x in schema['timelines'] if '/msprof_' in x['path'])
    data=load(tracefile);events=data.get('traceEvents',[]) if isinstance(data,dict) else data
    main_events=[x for x in events if x.get('name')==main['op_name'] and x.get('ph')=='X']
    warm_events=[x for x in events if x.get('name')==warm['op_name'] and x.get('ph')=='X']
    exact=len(main_events)==1;start=end=None
    mapping='No uniquely associated main HWTS boundary or warm PMU alignment observed'
    if exact:
        start=float(main_events[0]['ts']);end=start+float(main_events[0]['dur'])
        mapping='Exact named main kernel timeline interval'
    elif pmu and warm_pmu and len(warm_events)==1 and math.isclose(
        (warm_pmu['end_time']-warm_pmu['start_time'])/1000,warm_pmu['aiv_total_time'],rel_tol=1e-5):
        offset=float(warm_events[0]['ts'])-warm_pmu['start_time']/1000
        start=offset+pmu['start_time']/1000;end=offset+pmu['end_time']/1000
        mapping='Device PMU ns shifted by matching warm-task timeline; main HWTS event is missing'
    sdma=[x for x in events if x.get('name')=='SDMA_SQE' and x.get('ph')=='X']
    selected=[x for x in sdma if float(x['ts'])<end and float(x['ts'])+float(x.get('dur',0))>start] if start is not None else []
    durations=sorted(float(x.get('dur',0)) for x in selected)
    spans=sorted((max(start,float(x['ts'])),min(end,float(x['ts'])+float(x.get('dur',0)))) for x in selected)
    merged=[]
    for a,b in spans:
        if not merged or a>merged[-1][1]:merged.append([a,b])
        else:merged[-1][1]=max(merged[-1][1],b)
    coverage=sum(b-a for a,b in merged)
    args=sorted({k for event in selected for k in event.get('args',{})})
    expected_sqes=load(q/'app.result.json')['expected_total_sqes']
    a=dict(read_only=True,no_device_work_launched=True,metadata_main=main,main_pmu=pmu or dict(aiv_total_time=None),
        unique_vector_pmu_observed=pmu is not None,
        main_hardware_task_time=main_task,
        aiv_hardware_activity_percent={k:100*pmu[k] for k in ('aiv_scalar_ratio','aiv_mte2_ratio','aiv_mte3_ratio','aiv_vec_ratio')} if pmu else None,
        pipe_wait_hardware_counter_present=any('wait' in k.lower() for k in (pmu or {})),
        pipe_activities_are_not_assumed_mutually_exclusive=True,
        main_window=dict(start_us=start,end_us=end,duration_us=end-start if start is not None else None,
            mapping=mapping,exact_main_hwts_boundary_observed=exact),
        sdma=dict(total_visible_events=len(sdma),visible_events_in_estimated_main=len(selected) if start is not None else None,
            expected_sqe_count=expected_sqes,visible_to_expected_count_ratio=len(selected)/expected_sqes if start is not None else None,
            min_duration_us=min(durations) if durations else None,
            median_duration_us=statistics.median(durations) if durations else None,
            p95_duration_us=durations[int(.95*(len(durations)-1))] if durations else None,
            max_duration_us=max(durations) if durations else None,
            first_visible_start_us=min((float(x['ts']) for x in selected),default=None),
            last_visible_end_us=max((float(x['ts'])+float(x.get('dur',0)) for x in selected),default=None),
            visible_event_union_us=coverage if start is not None else None,
            visible_event_union_fraction_of_estimated_window=coverage/(end-start) if start is not None and end>start else None,
            union_fraction_is_not_engine_busy=True,exported_argument_fields=args,
            physical_stream_ids=sorted({str(x.get('args',{}).get('Physic Stream Id')) for x in selected}),
            engine_identity_observed=False,sq_occupancy_observed=False,
            packet_bytes_observed=False,complete_trace_proven=False))
    originals=[]
    for directory,pattern in (('fourstage-20261222','c8-n2540-m1-w2-b512*.command.json'),
        ('payload-sweep-200k-31537','c32-n6250-m1-w2-b4096*.command.json')):
        d=ROOT/directory;receipt=next(iter(sorted(d.glob(pattern))),None)
        if receipt is None:continue
        prefix=receipt.name[:-len('.command.json')];files=[];records=[]
        for f in sorted(d.glob(prefix+'*')):
            if not f.is_file():continue
            files.append(dict(name=f.name,bytes=f.stat().st_size))
            if f.suffix=='.log' and f.stat().st_size<4*1024*1024:
                for line in f.read_text(errors='replace').splitlines():
                    if not line.lstrip().startswith('{'):continue
                    try:r=json.loads(line)
                    except ValueError:continue
                    if isinstance(r,dict):records.append(dict(keys=list(r),scalar_fields={k:v for k,v in r.items()
                        if isinstance(v,(bool,int,float,str)) and len(str(v))<120},
                        collection_sizes={k:len(v) for k,v in r.items() if isinstance(v,(list,dict))}))
        originals.append(dict(directory=directory,prefix=prefix,files=files,stdout_json_records=records[:4]))
    a['retained_generic_artifact_details']=originals
    save(q/'HARDWARE_ATTRIBUTION_AUDIT.json',a)
    if emit:print(json.dumps(a,ensure_ascii=True),flush=True)
    return a


def generic_schema():
    rows=[]
    for directory,pattern in (('fourstage-20261222','c8-n2540-m1-w2-b512*.command.json'),
        ('payload-sweep-200k-31537','c32-n6250-m1-w2-b4096*.command.json')):
        d=ROOT/directory;f=next(iter(sorted(d.glob(pattern))))
        prefix=f.name[:-len('.command.json')];records=[]
        for line in (d/(prefix+'.log')).read_text(errors='replace').splitlines():
            try:r=json.loads(line)
            except ValueError:continue
            if isinstance(r,dict) and 'queue_channel' not in r:records.append(r)
        raw=(d/(prefix+'.raw')).read_bytes()
        warm=(d/(prefix+'.warm.raw')).read_bytes()
        rows.append(dict(directory=directory,prefix=prefix,stdout_nonqueue_records=records,
            retained_validation=load(d/(prefix+'.validated.json')),
            raw_bytes=len(raw),first_raw_16Q=struct.unpack('<16Q',raw[:128]),
            warm_bytes=len(warm),first_warm_16Q=struct.unpack('<16Q',warm[:128])))
    save(P/'GENERIC_VALIDATION_SCHEMA.json',rows)
    print(json.dumps(dict(read_only=True,no_device_work_launched=True,generic_schema=rows)),flush=True)

def run_case(tag,c,inventory):
    d=ROOT/c['directory'];assert sha(d/'host')==c['host_sha'] and sha(d/'kernel.bin')==c['kernel_sha']
    q=P/tag
    if q.exists() and (q/'capture.receipt.json').exists():
        receipt=load(q/'capture.receipt.json');assert receipt['exit_code']==0,'Previous capture failed: inspect before recovery'
        app=validate_app(q,c);data=analyze(q)
        return app,data
    assert not q.exists(),'Unknown prior capture effects: inspect before replay'
    snapshot=gate(tag,inventory)
    if snapshot is None:return None,None
    q.mkdir()
    prefix=str(q/'app')
    if c['kind']=='rr32':argv=[str(d/'host'),str(d/'kernel.bin'),'1',str(c['workers']),prefix]
    else:argv=[str(d/'host'),str(d/'kernel.bin'),str(c['channels']),str(c['count']),'1','2',str(c['bytes']),'128','1','0',prefix]
    helptext=(P/'msprof-help.stdout.log').read_text(errors='replace')
    (q/'profile').mkdir()
    options=['--application='+shlex.join(argv),'--output='+str(q/'profile'),'--task-time=on','--ai-core=on',
        '--aic-mode=task-based','--aic-metrics=PipeUtilization','--runtime-api=on',
        '--sys-hardware-mem=on','--sys-hardware-mem-freq=100','--sys-devices=1',
        '--type=text']
    assert all(x.split('=',1)[0] in helptext for x in options),'Unsupported profiler option requested'
    command=[str(MSPROF),*options]
    save(q/'capture.command.json',dict(argv=command,application_argv=argv,gate=snapshot,
        host_sha256=c['host_sha'],kernel_sha256=c['kernel_sha'],msprof_sha256=sha(MSPROF),
        configuration=c,phase='profiled_only',prewarm_enabled=True,
        steady_kernel_focus='Resolve main kernel by task/name; exclude independent warm kernel from metrics'))
    started=time.time()
    with (q/'capture.stdout.log').open('w') as out,(q/'capture.stderr.log').open('w') as err:
        proc=subprocess.Popen(command,cwd=q,stdout=out,stderr=err,start_new_session=True)
        try:code=proc.wait(timeout=420)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid,signal.SIGTERM)
            try:proc.wait(timeout=10)
            except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
            code=124
    save(q/'capture.receipt.json',dict(exit_code=code,started_epoch=started,finished_epoch=time.time(),
        stdout_sha256=sha(q/'capture.stdout.log'),stderr_sha256=sha(q/'capture.stderr.log')))
    if code:
        save(P/'STOP_CAPTURE.json',dict(case=tag,exit_code=code,app_result_exists=(q/'app.result.json').exists(),later_cases_stopped=True))
        raise RuntimeError('Profiler command failed; inspect retained capture '+tag)
    app=validate_app(q,c)
    profiles=sorted(x for x in (q/'profile').iterdir() if x.is_dir() and x.name.startswith('PROF'))
    assert profiles,'Application completed but profiler did not create a PROF directory'
    for index,directory in enumerate(profiles):
        export=[str(MSPROF),'--export=on','--output='+str(directory),'--summary-format=csv','--type=text']
        with (q/('export-%d.stdout.log'%index)).open('w') as out,(q/('export-%d.stderr.log'%index)).open('w') as err:
            result=subprocess.run(export,cwd=q,stdout=out,stderr=err,timeout=240)
        save(q/('export-%d.receipt.json'%index),dict(argv=export,exit_code=result.returncode,
            stdout_sha256=sha(q/('export-%d.stdout.log'%index)),stderr_sha256=sha(q/('export-%d.stderr.log'%index))))
        assert result.returncode==0,'Offline export failed: retain raw capture, do not replay application'
    data=analyze(q)
    save(q/'PROFILED_APPLICATION_VALIDATED.json',dict(profiled_only=True,application=app,
        configuration=c,app_result_sha256=sha(q/'app.result.json'),capture_receipt_sha256=sha(q/'capture.receipt.json')))
    return app,data

def main(config,gate_source):
    assert config['port']==31537 and socket.gethostname()=='notebook-33892208-cbd5-4420-bc87-7701f7e87bdb'
    P.mkdir(parents=True,exist_ok=True)
    os.environ['PATH']=str(CANN/'tools/profiler/bin')+':'+str(CANN/'bin')+':'+os.environ.get('PATH','')
    os.environ['LD_LIBRARY_PATH']=str(CANN/'aarch64-linux/lib64')+':/usr/local/Ascend/driver/lib64/driver:'+os.environ.get('LD_LIBRARY_PATH','')
    if config['phase']=='P1_recovery':
        rows=[]
        for name,pattern in (('c8ch','c8-n2540-m1-w2-b512*.command.json'),
            ('d4k','c32-n6250-m1-w2-b4096*.command.json')):
            c=CASES[name];d=ROOT/c['directory'];receipt=next(iter(sorted(d.glob(pattern))))
            prefix=receipt.name[:-len('.command.json')]
            try:
                validate_app(d,c,prefix,prefix+'.log',persist=False);error=None
            except Exception:error=traceback.format_exc(limit=2)
            raw=(d/(prefix+'.raw')).read_bytes();samples=list(struct.iter_unpack('<16Q',raw))
            rows.append(dict(case=name,validation_error=error,first_three_samples=samples[:3],
                field_unique_values={str(i):sorted({r[i] for r in samples})[:40] for i in (0,1,4,5,6,7,8,9,10,11,12,13,14,15)},
                warm_sample=struct.unpack('<16Q',(d/(prefix+'.warm.raw')).read_bytes())))
        cases=[]
        for q in sorted(P.iterdir()):
            if not q.is_dir():continue
            item=dict(case=q.name,capture=load(q/'capture.receipt.json') if (q/'capture.receipt.json').exists() else None,
                validated=(q/'PROFILED_APPLICATION_VALIDATED.json').exists(),
                attribution=(q/'HARDWARE_ATTRIBUTION_AUDIT.json').exists())
            if item['capture'] and item['capture']['exit_code']==0:
                try:
                    c=load(q/'capture.command.json')['configuration'];validate_app(q,c)
                    item['app_validation']='PASS'
                    if not item['attribution']:
                        analyze(q);attribution(q,emit=False);item['attribution_audit']='PASS'
                except Exception:item['validation_or_attribution_error']=traceback.format_exc(limit=3)
                if not item['validated'] or not item['attribution']:
                    item['export_receipts']=[load(f) for f in sorted(q.glob('export-*.receipt.json'))]
                    item['bounded_capture_tail']=(q/'capture.stdout.log').read_text(errors='replace').splitlines()[-5:]
                    schema=q/'EXPORT_SCHEMA_AND_CANDIDATES.json'
                    if schema.exists():
                        for d in load(schema)['sqlite_tables']:
                            if d['path'].endswith('ai_core_op_summary.db'):
                                db=sqlite3.connect('file:'+str(q/d['path'])+'?mode=ro',uri=True);db.row_factory=sqlite3.Row
                                item['kernel_metadata']=[dict(r) for r in db.execute('SELECT * FROM ge_summary')]
                                db.close()
            cases.append(item)
        print(json.dumps(dict(read_only=True,no_device_work_launched=True,live=live(),generic_validation=rows,cases=cases,
            wait_state=load(P/'wait-state.json') if (P/'wait-state.json').exists() else None)),flush=True)
        return
    if config['phase']=='P1_attribution':
        attribution(P/'a32-r1-collect-v2');return
    if config.get('generic_schema'):generic_schema()
    if config.get('legacy_preflight'):
        for name,pattern in (('c8ch','c8-n2540-m1-w2-b512*.command.json'),
            ('d4k','c32-n6250-m1-w2-b4096*.command.json')):
            c=CASES[name];d=ROOT/c['directory'];receipt=next(iter(sorted(d.glob(pattern))))
            prefix=receipt.name[:-len('.command.json')]
            validate_app(d,c,prefix,prefix+'.log',persist=False)
        print(json.dumps(dict(generic_validator_legacy_preflight='PASS',read_only=True)),flush=True)
    if config['phase']=='P1_hardware_inspect':
        hardware_inspect(P/'a32-r1-collect-v2');return
    if config['phase']=='P1_inspect':
        rows=[]
        for q in sorted(P.iterdir()):
            if not q.is_dir():continue
            row=dict(case=q.name,receipt=load(q/'capture.receipt.json') if (q/'capture.receipt.json').exists() else None,
                application_result=load(q/'app.result.json') if (q/'app.result.json').exists() else None)
            for f in (q/'capture.stdout.log',q/'capture.stderr.log'):
                if f.exists():
                    lines=f.read_text(errors='replace').splitlines()
                    selected=[s for s in lines if re.search(r'error|warn|fail|unsupported|permission',s,re.I)]
                    row[f.name]=(selected or lines[-5:])[:8]
            rows.append(row)
        print(json.dumps(dict(read_only=True,live=live(),cases=rows)),flush=True);return
    assert config['phase'] in ('P1_pilot','P1') and not live(),'Own profiler/application already running'
    if config.get('wait') and (P/'wait-state.json').exists():
        deadline=load(P/'wait-state.json')['next_check_epoch'];assert deadline-time.time()<=305
        print(json.dumps(dict(waiting_until=deadline)),flush=True)
        while time.time()<deadline:time.sleep(min(30,max(0,deadline-time.time())))
    if (P/'STOP_CAPTURE.json').exists():
        resolution=P/'PRELAUNCH_EXPORT_MODE_RECOVERY.json'
        if config.get('recover_prelaunch') and not resolution.exists():
            stop=load(P/'STOP_CAPTURE.json');old=P/'a32-r1'
            receipt=load(old/'capture.receipt.json')
            assert stop['case']=='a32-r1' and receipt['exit_code']==255
            assert receipt['finished_epoch']-receipt['started_epoch']<1
            assert 'Analysis output path' in (old/'capture.stdout.log').read_text()
            assert 'does not exist' in (old/'capture.stdout.log').read_text()
            assert not list(old.glob('app.*')) and not (old/'profile').exists(), 'Unknown application effects'
            save(resolution,dict(previous_stop_sha256=sha(P/'STOP_CAPTURE.json'),previous_stop=stop,
                previous_receipt_sha256=sha(old/'capture.receipt.json'),no_application_launched=True,
                correction='Collect application without --export; then export retained PROF data offline',
                new_case='a32-r1-collect-v2'))
        assert resolution.exists() and load(resolution)['previous_stop_sha256']==sha(P/'STOP_CAPTURE.json'), 'Unresolved capture failure: stop later cases'
    if not (P/'msprof-help.stdout.log').exists():
        r=subprocess.run([str(MSPROF),'--help'],capture_output=True,timeout=30)
        (P/'msprof-help.stdout.log').write_bytes(r.stdout);(P/'msprof-help.stderr.log').write_bytes(r.stderr)
        assert r.returncode==0
    helptext=(P/'msprof-help.stdout.log').read_text(errors='replace')
    save(P/'CAPABILITY_BOUNDARY.json',dict(msprof_sha256=sha(MSPROF),
        explicitly_advertised={k:k in helptext for k in ('--stars-acsq','--sys-hardware-mem','--aic-metrics','--runtime-api','--hccl')},
        effective_capabilities=pathlib.Path('/proc/self/status').read_text().split('CapEff:',1)[1].splitlines()[0].strip(),
        no_sdma_busy_or_sq_watermark_claim_without_exported_fields=True,
        sys_hardware_sampling_period_ms=10,main_kernels_may_be_shorter_than_sampling_period=True))
    if not (P/'RETAINED_GENERIC_OUTPUT_SCHEMAS.json').exists():
        originals=[]
        for name in ('fourstage-20261222','payload-sweep-200k-31537'):
            d=ROOT/name;receipt=next(iter(sorted(d.glob('*.command.json'))),None)
            if receipt is None:continue
            prefix=receipt.name[:-len('.command.json')];records=[]
            for f in sorted(d.glob(prefix+'*.json')):
                if f.stat().st_size>2*1024*1024:continue
                try:a=load(f)
                except ValueError:continue
                if not isinstance(a,dict):continue
                records.append(dict(name=f.name,keys=list(a)[:80],scalar_fields={k:v for k,v in a.items()
                    if isinstance(v,(bool,int,float,str)) and len(str(v))<180}))
            originals.append(dict(directory=name,records=records))
        save(P/'RETAINED_GENERIC_OUTPUT_SCHEMAS.json',originals)
    if config['phase']=='P1_pilot':
        print(json.dumps(dict(retained_generic_output_schemas=load(P/'RETAINED_GENERIC_OUTPUT_SCHEMAS.json'))),flush=True)
    ns={};exec(compile(gate_source,'retained_gate.py','exec'),ns)
    plans=[('a32-r1-collect-v2',CASES['a32'])] if config['phase']=='P1_pilot' else [
        (('a32-r1-collect-v2' if name=='a32' and rep==1 else name+'-r'+str(rep)),CASES[name])
            for rep in (1,2) for name in config.get('cases',('a32','b8','c8ch','d4k'))]
    for tag,c in plans:
        assert c in CASES.values()
        app,data=run_case(tag,c,ns['inventory'])
        if app is None:return
        if config.get('compact'):
            audit=attribution(P/tag,emit=False)
            print(json.dumps(dict(case_complete=tag,profiled_application_correct=True,
                hardware_activity=audit['aiv_hardware_activity_percent'] if audit else None,
                sdma=audit['sdma'] if audit else None,main_pmu_us=audit['main_pmu']['aiv_total_time'] if audit else None,
                archive_directory=str(P/tag),schema_sha256=sha(P/tag/'EXPORT_SCHEMA_AND_CANDIDATES.json'))),flush=True)
            continue
        schemas=[dict(path=x['path'],columns=x['columns'][:100],rows=x['rows'],labels=x['labels'],
            selected_rows=[dict(list(row.items())[:40]) for row in x['selected_rows'][:2]])
            for x in data['csv_tables'][:8]]
        tables=[]
        for db in data['sqlite_tables'][:3]:
            tables.append(dict(path=db['path'],tables=[dict(name=t['name'],columns=t['columns'][:25])
                for t in db.get('tables',[])[:12]],error=db.get('error')))
        timelines=[dict(path=t['path'],event_count=t['event_count'],categories=dict(list(t['categories'].items())[:15]),
            candidate_names=t['candidate_names'][:10],matched_kernel_events=[
                {k:v for k,v in e.items() if k!='args'} for e in t['matched_kernel_events'][:3]]) for t in data['timelines'][:2]]
        print(json.dumps(dict(case_complete=tag,profiled_application_correct=True,
            application_result_keys=list(app)[:35],profile_file_count=len(data['file_inventory']),
            csv_tables=schemas,sqlite_tables=tables,timelines=timelines,
            archive_directory=str(P/tag),schema_sha256=sha(P/tag/'EXPORT_SCHEMA_AND_CANDIDATES.json'))),flush=True)
    if len(plans)==8:
        assert not live(),'Own device collection still running'
        results=[]
        for tag,c in plans:
            q=P/tag;app=validate_app(q,c);audit=load(q/'HARDWARE_ATTRIBUTION_AUDIT.json')
            assert load(q/'capture.receipt.json')['exit_code']==0
            results.append(dict(case=tag,configuration=c,metadata=audit['metadata_main'],
                hardware_activity_percent=audit['aiv_hardware_activity_percent'],
                vector_pmu_us=audit['main_pmu']['aiv_total_time'],main_window=audit['main_window'],sdma=audit['sdma'],
                application=app,archive=str(q)))
        save(P/'FINAL_PROFILING_RESULTS.json',dict(complete=True,unique_cases=8,results=results,
            profiled_timings_are_not_baseline=True,pipe_wait_counter_observed=False,
            sq_occupancy_observed=False,sdma_engine_busy_observed=False,
            attribution_limit='Partial SDMA trace and absent SQ/engine counters prevent unique STARS-versus-SDMA bottleneck attribution'))
        inventory_rows={str(f.relative_to(P)):sha(f) for f in sorted(P.rglob('*')) if f.is_file() and
            f.name!='FINAL_PROFILING_PROVENANCE.json'}
        save(P/'FINAL_PROFILING_PROVENANCE.json',dict(artifacts=inventory_rows,hostname=socket.gethostname(),device=1,
            source_sha256=sha(pathlib.Path(__file__)) if '__file__' in globals() and pathlib.Path(__file__).is_file() else None))
        print(json.dumps(dict(profiling_complete=True,unique_cases=8,archive_directory=str(P),
            sha256={n:sha(P/n) for n in ('FINAL_PROFILING_RESULTS.json','FINAL_PROFILING_PROVENANCE.json')})),flush=True)
    print(json.dumps(dict(phase_complete=config['phase'],live=live(),no_profiled_bandwidth_used_as_baseline=True)),flush=True)
