"""Recognize carried reference cases without hiding measurements from the current run."""
MAIN = 'd488218ad678a81497a6422849d03894a1886b1c'
CARRY_RUN = 'combine-slice-e5b6781b-20261215-a2'
REV = '7f679f38de4cbb7f2774c2691cf7211c8aa26e98'


def empty_constructor_record(record, rank):
    session = record.get('session')
    expected = REV if session == 'candidate' else MAIN
    return (session in ['main_before', 'candidate', 'main_after'] and
            record.get('rank') == rank and record.get('revision') == expected and
            record.get('stage') == 'constructing' and record.get('complete') is False and
            record.get('cases') == [] and record.get('traces') == [] and
            not any(k in record for k in ['buffers_ready_seconds', 'ready_seconds']))


def channel11_constructor_interruption(text, external_nodes, empty_constructor_ranks):
    import re
    runtime = [line.strip() for line in text.splitlines() if line.strip().startswith('RuntimeError:')]
    forbidden = re.search(r'AssertionError:|(?:ValueError|TypeError|NameError|KeyError|OSError|ImportError|ModuleNotFoundError):|Segmentation fault|MISMATCH|TIMER_OUTPUT_CHANGED|run_fused|in run_forward|kernel execution failed|vector exception|cube exception', text, re.I)
    return bool(0 in external_nodes and empty_constructor_ranks == 8 and not forbidden and runtime and
                all('HcclChannelAcquire(' in line and 'COMM_ENGINE_AIV' in line and
                    'hccl.hpp:147' in line and line.endswith('failed: 11 (tcp connect fail)') for line in runtime) and
                'in __init__' in text and 'HCCLSymmetricBuffer' in text and
                'inference.py' in text and 'test_mega_moe.py' in text)


def shutdown_cleanup_interruption(text, external_nodes, empty_constructor_ranks, events):
    import re
    frames = re.findall(r'File "([^"]+)"', text)
    return bool(external_nodes and empty_constructor_ranks == 8 and frames and
                all('/torch_npu/' in path for path in frames) and
                '_npu_shutdown(success)' in text and 'KeyboardInterrupt' in text and
                not re.search(r'RuntimeError:|AssertionError:|ProcessExitedException:|Segmentation fault|MISMATCH|kernel execution failed', text) and
                any(e.get('reason') == 'host_interference' and e.get('signal') == 15 for e in events))


def recovered_constructor_record(record, previous, rank):
    source = f'/dev/shm/{CARRY_RUN}-node{rank//8}/main_before_a2/rank{rank:04d}.json'
    if not (record.get('rank') == rank and record.get('revision') == MAIN and
            record.get('session') == 'main_before' and record.get('stage') == 'constructing' and
            record.get('complete') is False and record.get('traces') == [] and
            not any(k in record for k in ['buffers_ready_seconds', 'ready_seconds'])):
        return False
    cases = record.get('cases', [])
    if [(c.get('group'), c.get('bs')) for c in cases] != [('G0', 32), ('G0', 64)]:
        return False
    if previous.get('rank') != rank or previous.get('revision') != MAIN:
        return False
    if [{k: v for k, v in c.items() if k != 'recovered_from'} for c in cases] != previous.get('cases'):
        return False
    return all(c.get('recovered_from') == source and c.get('correctness') and
               c.get('bitwise_reference') and c.get('max_diff') == 0 and
               c.get('urma_rows') == c.get('expected_urma_rows') and
               len(c.get('samples_us', [])) == 30 for c in cases)


CPU = r'''
import json,pathlib,re
exec(CLASSIFIER)
exec(CARRY_GUARD)
base=pathlib.Path('/dev/shm')/(RUN+'-node'+str(NODE))/LABEL
p=base/'worker.log'
if not p.is_file():
 print(json.dumps({'node':NODE,'known':False}));raise SystemExit(0)
with p.open('rb') as stream:
 stream.seek(max(0,p.stat().st_size-96000));text=stream.read().decode('utf-8',errors='replace')
plog=''
for pid in sorted(set(re.findall(r'PID:(\d+)',text)))[:8]:
 for directory in ['/root/ascend/log/debug/plog','/root/ascend/log/run/plog']:
  for path in sorted(pathlib.Path(directory).glob('plog-'+pid+'*'))[-4:]:
   if path.is_file():
    with path.open('rb') as stream:
     stream.seek(max(0,path.stat().st_size-131072));plog+=stream.read().decode('utf-8',errors='replace')
records=list(base.glob('rank*.json'))
recovered_only=bool(records)
for path in records:
 try:
  record=json.loads(path.read_text());rank=record['rank']
  assert rank//8==NODE and path.name==f'rank{rank:04d}.json'
  previous=pathlib.Path('/dev/shm')/(CARRY_RUN+'-node'+str(NODE))/'main_before_a2'/path.name
  recovered_only &= recovered_constructor_record(record,json.loads(previous.read_text()),rank)
 except (OSError,ValueError,KeyError,AssertionError):recovered_only=False
result=classify(text,plog,EXTERNAL_NODES,0 if recovered_only else len(records))
empty_ranks=set()
for path in base.glob('progress-rank*.json'):
 try:
  record=json.loads(path.read_text());rank=record['rank']
  if rank//8==NODE and path.name==f'progress-rank{rank:04d}.json' and empty_constructor_record(record,rank):empty_ranks.add(rank)
 except (OSError,ValueError,KeyError):pass
if not records and channel11_constructor_interruption(text,EXTERNAL_NODES,len(empty_ranks)):
 result.update(safe_interrupted_init=True,retry_reason='AIV_channel_acquire_tcp11_in_empty_constructor_with_rank0_external_occupancy')
audit=base/'cleanup-events.jsonl'
events=[json.loads(line) for line in audit.read_text().splitlines() if line.strip()] if audit.exists() else []
if not records and shutdown_cleanup_interruption(text,EXTERNAL_NODES,len(empty_ranks),events):
 result.update(safe_interrupted_init=True,retry_reason='torch_npu_shutdown_interrupted_after_audited_own_cleanup_before_measurements')
result.update(node=NODE,known=True,log_bytes=p.stat().st_size,rank_records=len(records),
              verified_carried_constructor_records=len(records) if recovered_only else 0,
              verified_empty_constructor_ranks=len(empty_ranks))
print(json.dumps(result))
'''

LOG_CHECK = r'''
import concurrent.futures,json,subprocess
def one(node):
 code='RUN='+repr(RUN)+'\nLABEL='+repr(LABEL)+'\nNODE='+str(node)+'\nEXTERNAL_NODES='+repr(EXTERNAL_NODES)+'\nCLASSIFIER='+repr(CLASSIFIER)+'\nCARRY_GUARD='+repr(CARRY_GUARD)+'\n'+CPU
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -B -'],input=code,text=True,capture_output=True,timeout=30)
  return json.loads(p.stdout) if p.returncode==0 else {'node':node,'known':False}
 except Exception:return {'node':node,'known':False}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))
print(json.dumps({'nodes':nodes}))
'''


def source():
    from pathlib import Path
    return Path(__file__).read_text().split('\nCPU = ', 1)[0]
