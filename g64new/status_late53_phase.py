"""One bounded read-only snapshot of phase01 receipts, cases, matching processes and log mtimes."""
from connection import *
from control_fanout import fanout
import base64,datetime,sqlite3,sys,time
TASK='g64-a59d93d6-late53-phase01'
LABELS=['late53-w1-invalid01','late53-w1-free-check01','late53-w1-zero-clock-check01','late53-w1-400-clock-check01','late53-w1-p5600-budget01','late53-w1-p5150-budget01']
def utc(stamp):return datetime.datetime.fromtimestamp(stamp,datetime.timezone.utc).isoformat()
def file_info(path):
    if not path.is_file():return dict(exists=False)
    st=path.stat();return dict(exists=True,bytes=st.st_size,mtime_utc=utc(st.st_mtime),age_s=round(time.time()-st.st_mtime,3))
def load_json(path):
    try:return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError,ValueError) as exc:return dict(read_error=type(exc).__name__)
root=Path.cwd();execution=root/'runs'/TASK/'1/execution'
receipt=load_json(execution/'execution.json')
local=dict(snapshot_utc=utc(time.time()),task_id=TASK,execution_receipt={k:receipt[k] for k in ['status','exit_code','pid','started','finished','read_error'] if k in receipt},files={name:file_info(execution/name) for name in ['execution.json','stdout.log','stderr.log']})
db=root/'bridge.sqlite3'
if db.is_file():
    try:
        conn=sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=3);conn.row_factory=sqlite3.Row
        row=conn.execute('SELECT task_id,iteration,state FROM tasks WHERE task_id=? AND iteration=1',(TASK,)).fetchone()
        local['bridge_task']=dict(row) if row else None
        out=[]
        for row in conn.execute('SELECT id,text,sent,created FROM outbox WHERE text LIKE ? ORDER BY created DESC LIMIT 5',('%'+TASK+'%',)):
            payload=row['text'].split('\n',1)[-1] if row['text'].startswith('CROSS_ZONE\n') else row['text']
            try:event=json.loads(payload)
            except ValueError:continue
            if event.get('task_id')==TASK:out.append(dict(event_id=event.get('event_id'),type=event.get('type'),status=event.get('status'),reason=event.get('reason'),execution=event.get('execution'),sent=bool(row['sent']),created_utc=utc(row['created'])))
        local['matching_outbox_events']=out;conn.close()
    except (OSError,sqlite3.Error) as exc:local['bridge_db_read_error']=type(exc).__name__
pid=receipt.get('pid')
if sys.platform=='win32' and isinstance(pid,int) and pid>0:
    command="$p=Get-Process -Id "+str(pid)+" -ErrorAction SilentlyContinue; if($null -eq $p){'null'}else{[pscustomobject]@{pid=$p.Id;name=$p.ProcessName;start_utc=$p.StartTime.ToUniversalTime().ToString('o')} | ConvertTo-Json -Compress}"
    try:
        p=subprocess.run(['powershell','-NoProfile','-NonInteractive','-Command',command],capture_output=True,text=True,timeout=12)
        local['saved_execution_process']=json.loads(p.stdout.strip()) if p.returncode==0 and p.stdout.strip() else dict(query_exit_code=p.returncode)
    except (OSError,ValueError,subprocess.TimeoutExpired) as exc:local['saved_execution_process']=dict(query_error=type(exc).__name__)
local['driver_record']=file_info(evidence/'late53-driver.json')
if local['driver_record']['exists']:
    record=load_json(evidence/'late53-driver.json');local['driver_record'].update({k:record[k] for k in ['revision','driver_sha256','nodes'] if k in record})
local['phase_summary']=file_info(evidence/'late53-phase01-summary.json')
if local['phase_summary']['exists']:
    saved=load_json(evidence/'late53-phase01-summary.json');local['phase_summary'].update({k:saved[k] for k in ['library_revision','completed_cases','phase_wall_s','read_error'] if k in saved})
cases=[]
for label in LABELS:
    path=evidence/'cases'/(label+'-summary.json');row=dict(label=label,summary=file_info(path),config=file_info(evidence/'cases'/(label+'-config.json')),args=file_info(evidence/(label+'-args.json')))
    if row['summary']['exists']:
        saved=load_json(path);row['result']={k:saved[k] for k in ['status','returncode','pass_rank_count','validated_rounds_per_rank','invalid_cases_rejected_per_rank','independent_post_probe_rounds_per_rank','initial_wait_samples','clock_model_count','read_error'] if k in saved}
        row['timing_states_completed']=len(saved.get('timing',[]))
    cases.append(row)
local['cases']=cases
for stream in ['stdout.log','stderr.log']:
    path=execution/stream
    if path.is_file():
        with path.open('rb') as f:f.seek(max(0,path.stat().st_size-262144));tail=f.read().decode('utf-8',errors='replace')
        if stream=='stdout.log':
            records=[]
            for line in tail.splitlines():
                try:saved=json.loads(line)
                except ValueError:continue
                if isinstance(saved,dict) and isinstance(saved.get('case'),dict) and saved['case'].get('label') in LABELS:records.append(dict(label=saved['case']['label'],status=saved.get('status'),returncode=saved.get('returncode'),pass_rank_count=saved.get('pass_rank_count')))
            local['saved_stdout_case_records']=records[-6:]
        else:
            errors=re.findall(r'^(AssertionError|CalledProcessError|TimeoutExpired|RuntimeError|FileNotFoundError|ValueError|PermissionError|OSError|SystemExit)(?=:|$)',tail,re.M)
            local['saved_stderr_last_exception_type']=errors[-1] if errors else None
print(json.dumps(dict(local_snapshot=local,scope='Read-only exact phase01 local state; no restart, replay, signal or test execution.')),flush=True)
probe=r'''
from pathlib import Path
import os,socket,json,re,time,datetime
index=int(os.environ['MA_CURRENT_INSTANCE_NAME'].rsplit('worker-',1)[-1]);assert 0<=index<8
assert JOB in os.environ.get('VC_WORKER_HOSTS','') and socket.gethostname()==NAMES[index]
def utc(stamp):return datetime.datetime.fromtimestamp(stamp,datetime.timezone.utc).isoformat()
def checkpoint(lines):
    for line in reversed(lines):
        tag=line.split(' ',1)[0]
        if tag in {'SETUP','CLOCK_TRAIN','CLOCK_MODEL','CLOCK_SCHEDULE','CONFIG_START','CONFIG_END','INITIAL_PACING','CHECK','SAMPLE','REJECT','CATCHUP_CONFIG','CATCHUP_RAW','CATCHUP_FREE','PASS','FAIL','RUNNER_EXIT'}:
            fields={'kind':tag}
            for key,value in re.findall(r'\b(rank|batch|iteration|index|code)=(-?[0-9]+)\b',line):fields[key]=int(value)
            for key,value in re.findall(r'\b(state|stage)=([A-Za-z0-9_.-]+)\b',line):fields[key]=value
            return fields
    return None
logs=[]
for label in LABELS:
    out=Path(BASE)/'results'/label;rows=[]
    if out.is_dir():
        for path in sorted(out.glob('rank*.log')):
            if not re.fullmatch(r'rank[0-9]+\.log',path.name):continue
            try:
                st=path.stat()
                with path.open('rb') as stream:stream.seek(max(0,st.st_size-16384));lines=stream.read().decode('utf-8',errors='replace').splitlines()
                rows.append(dict(rank=int(path.stem[4:]),bytes=st.st_size,mtime_utc=utc(st.st_mtime),age_s=round(time.time()-st.st_mtime,3),last_checkpoint=checkpoint(lines),tail_has_PASS=any(l.startswith('PASS rank=') for l in lines),tail_has_FAIL=any(l.startswith('FAIL rank=') or l.startswith('MISMATCH ') for l in lines)))
            except OSError as exc:rows.append(dict(rank=int(path.stem[4:]),read_error=type(exc).__name__))
    if rows:
        dated=[r for r in rows if 'mtime_utc' in r];counts={}
        for r in rows:
            kind=(r.get('last_checkpoint') or {}).get('kind','unknown');counts[kind]=counts.get(kind,0)+1
        logs.append(dict(label=label,rank_log_count=len(rows),PASS_in_tail_count=sum(r.get('tail_has_PASS',False) for r in rows),FAIL_in_tail_count=sum(r.get('tail_has_FAIL',False) for r in rows),oldest_mtime_utc=min((r['mtime_utc'] for r in dated),default=None),newest_mtime_utc=max((r['mtime_utc'] for r in dated),default=None),oldest_age_s=max((r['age_s'] for r in dated),default=None),newest_age_s=min((r['age_s'] for r in dated),default=None),last_checkpoint_counts=counts,_details=rows))
if logs:
    latest=max(logs,key=lambda row:row['newest_mtime_utc'] or '')['label']
    for row in logs:
        details=row.pop('_details')
        if row['label']==latest:row['latest_case_rank_details']=details
processes=[]
allowed={'alltoall_late53-v1','mpirun','timeout','mpicxx','g++','c++','aarch64-linux-gnu-g++','cc1plus','collect2','ld','ld.lld'}
try:uptime=float(Path('/proc/uptime').read_text().split()[0]);ticks=os.sysconf('SC_CLK_TCK')
except (OSError,ValueError):uptime=None;ticks=None
for path in Path('/proc').iterdir():
    if not path.name.isdigit():continue
    try:
        name=Path(os.readlink(path/'exe')).name
        if name not in allowed:continue
        argv=(path/'cmdline').read_bytes().split(b'\0');decoded=[a.decode(errors='replace') for a in argv if a]
        if not any(BASE+'/' in a for a in decoded):continue
        if name=='alltoall_late53-v1' and (not decoded or decoded[0]!=BASE+'/late53/off/alltoall_late53-v1'):continue
        stat=(path/'stat').read_text().rsplit(') ',1)[1].split()
        row=dict(pid=int(path.name),name=name,state=stat[0],ppid=int(stat[1]))
        if uptime is not None:
            row['elapsed_s']=round(uptime-int(stat[19])/ticks,3);row['cpu_time_s']=round((int(stat[11])+int(stat[12]))/ticks,3)
        try:row['wait_channel']=(path/'wchan').read_text().strip()[:80]
        except OSError:pass
        processes.append(row)
    except (OSError,ValueError,IndexError):continue
print('__LATE53_STATUS__'+json.dumps(dict(index=index,hostname=socket.gethostname(),snapshot_utc=utc(time.time()),matching_process_count=len(processes),processes=sorted(processes,key=lambda r:r['pid'])[:24],logs=logs),separators=(',',':')))
'''.replace('JOB',repr(job)).replace('NAMES',repr(names)).replace('LABELS',repr(LABELS)).replace('BASE',repr(base))
rows=fanout(shlex.join(['python3','-c',probe]),timeout=45,label='late53-phase01-status-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S'))
workers=[json.loads(base64.b64decode(row['stdout']).decode().rsplit('__LATE53_STATUS__',1)[1]) for row in rows]
assert {w['index'] for w in workers}==set(range(8))
result=dict(worker_snapshots=workers,scope='One bounded read-only snapshot of only matching phase driver/MPI/compiler processes and known result logs; timestamps reflect last file write, not proof of device progress. No signals, test launches, rebuilds, replay or changes to original logs.')
payload=json.dumps(result,separators=(',',':'))
if len(payload.encode())>50000:
    for worker in workers:
        worker['processes']=sorted(worker['processes'],key=lambda p:(p['name']!='alltoall_late53-v1',p['pid']))[:16]
        for row in worker['logs']:row.pop('latest_case_rank_details',None)
    result['detail_reduced_to_bound_output']=True
    payload=json.dumps(result,separators=(',',':'))
assert len(payload.encode())<=50000,'status snapshot exceeds bounded output'
print(payload,flush=True)
