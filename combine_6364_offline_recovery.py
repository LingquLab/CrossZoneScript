"""Bounded ownership check and offline export; do not launch NPU work."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import combine_ep16_correctness as runner

CODE=r'''from pathlib import Path
import csv,json,os,re,shlex,signal,subprocess
processes=[]
for pid in pids:
    path=Path('/proc')/str(pid)
    item={'pid':pid,'alive':path.exists()}
    try:
        args=[value.decode('utf-8',errors='replace') for value in (path/'cmdline').read_bytes().split(bytes([0])) if value]
        item['executable']=(path/'exe').resolve().name
        item['task_source_path']=any('/home/cyj/DeepGEMM-Ascend-combine-79e43c38a706' in value or
                                     '/home/cyj/DeepGEMM-Ascend-combine-8dba15f0ce95' in value for value in args)
        item['task_output_nonce']=any('b80ae775f99b' in value for value in args)
        item['bootstrap_port']=next((int(args[i+1]) for i,value in enumerate(args[:-1])
                                     if value=='--master-port' and args[i+1].isdigit()),None)
        item['script_names']=[Path(value).name for value in args if value.endswith('.py')][:2]
    except OSError:
        item['metadata']='unavailable'
    processes.append(item)
root=Path('/home/cyj/combine-6364-stage-profile-b80ae775f99b/profile')
directory=root/'profiler'/('rank-'+str(rank))
raw_count=sum(1 for path in directory.rglob('*') if path.is_file())
cann=Path('/usr/local/Ascend/ascend-toolkit/latest')
profiler=cann/'tools/profiler/bin/msprof'
setup=next(p for p in [cann/'set_env.sh',cann.parent/'set_env.sh'] if p.is_file())
export_code=None
if raw_count and not list(directory.rglob('op_summary*.csv')):
    command='source '+shlex.quote(str(setup))+'\n'+shlex.join([str(profiler),'--export=on','--output='+str(directory)])
    with (root/('offline-export-'+str(rank)+'.log')).open('wb') as capture:
        child=subprocess.Popen(['bash','-lc',command],stdin=subprocess.DEVNULL,stdout=capture,
                               stderr=subprocess.STDOUT,start_new_session=True)
        try:
            export_code=child.wait(timeout=45)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid,signal.SIGTERM)
            try:
                export_code=child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid,signal.SIGKILL)
                export_code=child.wait(timeout=5)
samples=[]
files=list(directory.rglob('op_summary*.csv'))
for path in files:
    with path.open(encoding='utf-8-sig',newline='') as source:
        for row in csv.DictReader(source):
            if 'pooled_combine_snapshot_trace' not in ' '.join(str(v) for k,v in row.items() if k and 'name' in k.lower()):
                continue
            metrics={}
            for key,value in row.items():
                if not key or not re.search(r'ratio|utilization|(?:scalar|vec|mte|aiv).*?(?:time|cycle)|task.*duration',key,re.I):
                    continue
                try:
                    metrics[key]=float(value.rstrip('%'))
                except (ValueError,AttributeError):
                    pass
            samples.append(metrics)
print('CZD_OFFLINE_RECOVERY '+json.dumps({'host':host,'processes':processes,'rank':rank,'raw_profile_files':raw_count,
                                        'export_exit_code':export_code,'csv_files':len(files),'matching_tasks':len(samples),
                                        'first_task_metrics':samples[:1],'npu_launched':False}))
'''

def probe(item):
    host,rank,pids=item
    code='host='+repr(host)+'\nrank='+repr(rank)+'\npids='+repr(pids)+'\n'+CODE
    return runner.remote_program(host,code,'CZD_OFFLINE_RECOVERY ',90)

with ThreadPoolExecutor(max_workers=2) as pool:
    hosts=list(pool.map(probe,[('7.248.102.63',0,[458414,458415,458416,458417,458418,458419,458420,458421,
                                               643839,643840,643841,643842,643843,643844,643845,643846]),
                               ('7.248.102.64',8,[])]))
Path('combine-6364-offline-recovery.json').write_text(json.dumps(hosts,indent=2),encoding='utf-8')
print(json.dumps({'hosts':hosts,'npu_launched':False}))
