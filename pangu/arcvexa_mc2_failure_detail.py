"""只读采集本轮 MC2 原始 rank 错误、对应进程 plog 和占用，不重跑设备任务。"""
import argparse
import concurrent.futures
import json
from pathlib import Path
import subprocess

from arcvexa_mc2_16p import OCCUPANCY

JOB = Path('D:/cross_zone/ArcVexa/run/experiments/mc2-16p-20261211T113944Z-08f8ffa0')
DETAIL = r'''
artifact=pathlib.Path(ARTIFACT)
assert artifact.is_relative_to('/home/c00996840/ai/ArcVexa/run'),'Artifact outside task deployment'
files=sorted(artifact.glob('operator-rank-*.json'))
summary=[];detail=[]
for p in files:
 x=json.loads(p.read_text())
 summary.append({k:x.get(k) for k in ('rank','world_size','device','status','cleanup','coordination_backend')})
 if x.get('rank') in SELECTED:
  error=str(x.get('error',''))
  item={'rank':x.get('rank'),'error':error[:5000],'cleanup_errors':[str(v)[:500] for v in (x.get('cleanup_errors') or [])[:3]],
        'sdk':x.get('sdk'),'correctness':x.get('correctness'),'dispatch_correctness':x.get('dispatch_correctness')}
  pids=set(re.findall(r'PID\s*[:=]\s*(\d+)',error,re.I))
  roots={pathlib.Path.home()/'ascend/log/debug/plog',pathlib.Path.home()/'ascend/log/run/plog'}
  if os.getenv('ASCEND_PROCESS_LOG_PATH'):
   base=pathlib.Path(os.environ['ASCEND_PROCESS_LOG_PATH']);roots.update((base,base/'debug/plog',base/'run/plog'))
  logs=[]
  for directory in sorted(roots):
   if not directory.is_dir():continue
   for pid in sorted(pids):
    for f in sorted(directory.glob('plog-'+pid+'_*'))[-2:]:
     if not f.is_file() or f.stat().st_mtime<artifact.stat().st_mtime-10:continue
     with f.open('rb') as stream:raw=stream.read(1000000)
     text=raw.decode('utf-8','replace')
     hits=[{'line':i,'text':line[:450]} for i,line in enumerate(text.splitlines(),1)
           if re.search(r'\bERROR\b|EI\d{4}|EE\d{4}|invalid|failed|error code|timeout',line,re.I)]
     modes=[{'line':i,'text':line[:450]} for i,line in enumerate(text.splitlines(),1) if re.search(r'OP_EXPANSION_MODE|opExpansionMode',line)]
     logs.append({'path':str(f),'bytes':f.stat().st_size,'matching_lines':len(hits),'first_errors':hits[:8],'mode_lines':modes[:3]})
     if len(logs)>=2:break
    if len(logs)>=2:break
   if len(logs)>=2:break
  item['pid_matches']=sorted(pids);item['plogs']=logs;detail.append(item)
print('ARCVEXA_DETAIL '+json.dumps({'hostname':socket.gethostname(),'artifact_dir':str(artifact),'rank_states':summary,
 'selected_rank_errors':detail,'occupancy_now':occupancy()}))
'''


def collect(node):
    source = OCCUPANCY + '\nARTIFACT=' + repr(node['artifact_dir']) + '\nSELECTED=' + repr([node['rank'] * 8]) + '\n' + DETAIL
    try:
        p = subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8',node['host'],'python3 -'],
                           input=source.encode(),capture_output=True,timeout=45)
        (JOB/(node['host']+'-detail.stdout.log')).write_bytes(p.stdout)
        (JOB/(node['host']+'-detail.stderr.log')).write_bytes(p.stderr)
        if p.returncode:
            return {'host':node['host'],'exit_code':p.returncode,'error_tail':p.stderr.decode('utf-8','replace')[-1000:]}
        lines=[s[len('ARCVEXA_DETAIL '):] for s in p.stdout.decode('utf-8').splitlines() if s.startswith('ARCVEXA_DETAIL ')]
        assert len(lines)==1,'Expected one diagnostic result'
        return {'host':node['host'],'evidence':json.loads(lines[0])}
    except (OSError,ValueError,AssertionError,subprocess.TimeoutExpired) as e:
        return {'host':node['host'],'error':type(e).__name__+': '+str(e)[:200]}


def main():
    global JOB
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge JSON 参数文件，支持 job_directory')
    parser.add_argument('--job-directory',type=Path,default=JOB,help='要读取的失败任务目录；默认是原始 AICPU_TS 失败记录')
    args=parser.parse_args()
    selected=args.job_directory
    if args.args_file:
        fields=json.loads(args.args_file.read_text(encoding='utf-8'))
        assert isinstance(fields,dict) and not set(fields)-{'job_directory'},'Unsupported diagnostic arguments'
        selected=Path(fields.get('job_directory',str(selected)))
    assert selected.resolve().is_relative_to(Path('D:/cross_zone/ArcVexa/run/experiments').resolve()),'Task directory outside authorized experiments'
    JOB=selected
    original=json.loads((JOB/'result.json').read_text(encoding='utf-8'))
    nodes=original.get('nodes',[])
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts=list(pool.map(collect,nodes))
    rank_states=[]
    for rank in original.get('ranks',[]):
        state={k:rank.get(k) for k in ('rank','device','status','cleanup','coordination_backend','error','dispatch_correctness')}
        if isinstance(state.get('error'),str):state['error']=state['error'][:400]
        rank_states.append(state)
    result={'read_only':True,'workloads_launched':False,'original_status':original['status'],
            'job_directory':str(JOB),'nodes':nodes,'rank_states':rank_states,'hosts':hosts,
            'occupancy_after_original':original.get('occupancy_after')}
    (JOB/'failure-detail.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    assert len(json.dumps(result).encode())<60000,'Full diagnostics retained in the job directory'
    print(json.dumps(result))


if __name__=='__main__':
    main()
