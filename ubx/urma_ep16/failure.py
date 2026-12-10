"""Read saved failure evidence without replaying cleanup, calibration or worker launches."""
import argparse,collections,json,os,re,shlex,shutil,subprocess
from pathlib import Path
REMOTE=r'''
import collections,json,pathlib,re,sys
root=pathlib.Path(sys.argv[1]);label=sys.argv[2];case=root/label
p=root/(label+'-phase.txt');controller=root/(label+'-controller.log')
def hits(path):
 if not path.is_file():return []
 lines=path.read_text(errors='replace').splitlines()
 selected=[line.strip() for line in lines if re.search(r'error|failed|timeout|mismatch|unsupported|invalid|AssertionError|RuntimeError|Traceback|File |set device|download:|queue snapshot:|open EP16 NDA provider:|dispatch completion:',line,re.I)]
 return [re.sub(r'[\x00-\x1f\x7f]',' ',line).replace(str(root),'<run>')[:260] for line in selected[-4:]]
worker_errors={}
for log in sorted(case.glob('rank*/worker.log')):
 found=hits(log)
 if found:worker_errors[log.parent.name]=found[-2:]
clock_errors={};clock_log_bytes={}
for log in sorted((case/'clock-calibration').glob('*.log')):
 clock_log_bytes[log.name]=log.stat().st_size
 found=hits(log)
 if found:clock_errors[log.name]=found[-2:]
validation={};validation_files={}
for file in sorted(case.glob('rank*/failure-round*.json')):
 assert file.stat().st_size<65536
 try:row=json.loads(file.read_text())
 except json.JSONDecodeError as error:
  validation_files[file.parent.name]={'bytes':file.stat().st_size,'parse_error':str(error)[:120]}
  continue
 queue_file=file.parent/f"failure-queues-round{row['round']}.json"
 if queue_file.exists():
  assert queue_file.stat().st_size<65536
  try:
   queues=json.loads(queue_file.read_text());assert queues['round']==row['round']
   row.update(queues)
  except json.JSONDecodeError as error:
   validation_files[file.parent.name+'/queues']={'bytes':queue_file.stat().st_size,'parse_error':str(error)[:120]}
 cores=row['cores']
 invalid=[[i,int(p[2]),int(p[3])] for i,p in enumerate(cores) if p[3]!=1 or p[2]!=0 or p[0]>=p[1]]
 validation[file.parent.name]={'round':row['round'],'output_matches':row['output_matches'],
  'expected_rows':row['expected_rows'],'begin_offset':row['begin_offset'],'end_offset':row['end_offset'],
  'abort_after_batch':row['abort_after_batch'],'core_status_counts':dict(collections.Counter(str(p[2]) for p in cores)),
  'invalid_core_count':len(invalid),'first_invalid_cores':invalid[:4]}
 item=validation[file.parent.name]
 if 'output_fields' in row:item['output_fields']=row['output_fields']
 if 'urma_wait_timeouts' in row:
  waits=row['urma_wait_timeouts']
  item['wait_timeout_count']=len(waits)
  item['wait_timeout_stage_counts']=dict(collections.Counter(str(record[2]) for record in waits))
  item['first_wait_timeout_records']=[record for stage in (1,2) for record in [r for r in waits if r[2]==stage][:2]]
 if 'urma_cqe_errors' in row:
  errors=row['urma_cqe_errors']
  item['urma_cqe_error_count']=len(errors)
  item['urma_cqe_status_counts']=dict(collections.Counter(str(q[7])+'/'+str(q[8]) for q in errors))
  item['first_urma_cqe_errors']=errors[:2]
 if 'nda_cq_timeouts' in row:
  timeouts=row['nda_cq_timeouts']
  def cq_state(owner,operation,consumer,depth):
   opcode=operation>>27
   if owner>>31!=int(bool(consumer&depth)) or opcode==31:return 'pending'
   return 'error' if opcode==30 else 'ready'
  patterns=[]
  for record in timeouts:
   consumer=record[2]|(record[3]<<32)
   patterns.append('/'.join(cq_state(record[i],record[i+1],consumer,record[4]) for i in (5,7,9)))
  item['nda_cq_timeout_count']=len(timeouts)
  item['nda_cq_snapshot_patterns']=dict(collections.Counter(patterns))
  item['first_nda_cq_timeouts']=timeouts[:2]
 durations=[p[1]-p[0] for p in cores if p[2]!=0 and p[1]>=p[0]]
 if durations:item['error_core_ticks']={'min':min(durations),'max':max(durations)}
 urma=row.get('urma_queues_after_batch',[]);nda=row.get('nda_queues_after_batch',[])
 if urma:
  item['urma_queues']={'count':len(urma),'pending':sum(q[3]!=q[4] for q in urma)}
 if nda:
  item['nda_queues']={'count':len(nda),'errors':sum(q[1]!=0 for q in nda),'pending':sum(q[3]!=q[4] for q in nda)}
 if file.parent.name in ('rank0','rank2','rank3','rank8'):
  item['urma_pending_details']=[[q[0],q[3],q[4],q[5],q[6]] for q in urma if q[3]!=q[4]][:4]
  item['nda_error_details']=[q for q in nda if q[1]!=0][:4]
active=collections.Counter()
for path in pathlib.Path('/proc').glob('[0-9]*/cmdline'):
 try:cmd=path.read_bytes().replace(b'\0',b' ').decode(errors='replace')
 except OSError:continue
 if str(root) not in cmd:continue
 for role in ('ubx_dispatch_hardware_ep16','ubx_clock_calibrate','run_dispatch_ep16'):
  if role in cmd:active[role]+=1;break
print(json.dumps({'phase':p.read_text().strip() if p.exists() else None,'controller':hits(controller),'worker_errors':worker_errors,'validation_failures':validation,'invalid_validation_files':validation_files,'clock_errors':clock_errors,'clock_log_bytes':clock_log_bytes,'clock_models':len(list((case/'clock-calibration').glob('*.model'))),'rank_logs':len(list(case.glob('rank*/worker.log'))),'summary':(case/'summary.json').exists(),'trace':(case/'dispatch.last.trace.json').exists(),'active':dict(active),'rootinfo_exists':pathlib.Path('/root/ubx-urma-bandwidth-397a33d9c9fe/same_zone_across_4p-rootinfo.json').is_file(),'nics_present':[i for i in range(8) if pathlib.Path('/sys/class/infiniband/hrn5_'+str(i)).exists()]}))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);a=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
 percent=float(a.get('percent',32.5));assert percent in (0.0,32.5)
 tag='32p5' if percent==32.5 else '0'
 rev=a['revision'];attempt=int(a.get('attempt',1));assert re.fullmatch('[0-9a-f]{40}',rev)
 host=a.get('host','root@90.90.93.188');assert host in ('root@90.90.93.188','root@90.90.93.84','root@90.90.93.184','root@90.90.93.79')
 suffix='-'+host.rsplit('.',1)[1] if not host.endswith('.188') else ''
 if percent==0:suffix+='-nda0'
 log=Path(f'urma-ep16-bs512-{rev[:7]}{suffix}-{attempt}.green.log');local=[]
 if log.is_file():
  selected=[line.strip() for line in log.read_text(errors='replace').splitlines() if re.search(r'AssertionError|RuntimeError|File |Traceback|Error:',line)]
  local=[re.sub(r'[\x00-\x1f\x7f]',' ',line)[:280] for line in selected[-5:]]
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
 root='/root/ubx-ep16-urma-'+rev[:12];label=f'bs512-full-nda{tag}-urma-{attempt}'
 r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,shlex.join(['python3','-',root,label])],input=REMOTE.encode(),capture_output=True,timeout=50)
 Path('urma-ep16-failure-evidence.green.log').write_bytes(r.stdout+r.stderr);assert r.returncode==0
 print(json.dumps({'green_log_exists':log.is_file(),'green_errors':local,'remote':json.loads(r.stdout)},separators=(',',':')))
if __name__=='__main__':main()
