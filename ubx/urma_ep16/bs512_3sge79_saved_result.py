"""Recover the actual BS512 outcome despite a partial rounds.jsonl line; do not replay any work."""
import argparse
import ast
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import textwrap

EXTRA='''
from collections import Counter
from pathlib import Path
assert str(root)=='/root/ubx-ep16-urma-904079d14f44'
assert label in ('bs512-full-nda32p5-urma-after-bs32-1','bs512-full-nda0-urma-bs512-control-1')
result={'host':'root@90.90.93.79','saved_only':True,'npu_work_launched':False,'signals_sent':0,
        'evidence':str(case),'clock_models':base['clock_models'],'worker_logs':base['rank_logs'],
        'summary_exists':base['summary'],'trace_exists':base['trace'],'active_own_processes':base['active'],
        'controller':base['controller'],'worker_errors':base['worker_errors'],
        'invalid_failure_files':base['invalid_validation_files'],'round_records':[]}
receipt=root/(label+'-receipt.json')
if receipt.is_file():
 row=json.loads(receipt.read_text())
 result['receipt']={key:row.get(key) for key in ('phase','error','test_passed','verified_rounds_per_rank',
  'rdma_percent','nda_stage_tokens','nda_provider_selection_log_count','worker_error_patterns','idle_prechecks')}
for rank in range(16):
 path=case/f'rank{rank}/rounds.jsonl';valid=[];bad=[]
 if path.is_file():
  assert path.stat().st_size<4*1024*1024
  lines=path.read_text(errors='replace').splitlines()
  for index,line in enumerate(lines,1):
   try:row=json.loads(line)
   except json.JSONDecodeError as error:
    bad.append({'line':index,'characters':len(line),'error_pos':error.pos,'message':error.msg,
                'near_error':line[max(0,error.pos-24):error.pos+24]})
   else:valid.append(row)
 result['round_records'].append({'rank':rank,'verified_rounds':[r['round'] for r in valid if r.get('verified') is True],
                                'invalid_lines':bad[:2]})
result['validation_failures']=[];patterns=Counter();fields=Counter();stages=Counter()
for name,row in sorted(base['validation_failures'].items(),key=lambda item:int(item[0][4:])):
 item={'rank':int(name[4:]),**{key:row.get(key) for key in ('round','output_matches','invalid_core_count',
       'core_status_counts','urma_cqe_error_count','nda_cq_timeout_count','nda_cq_snapshot_patterns','error_core_ticks',
       'urma_queues','nda_queues','first_nda_cq_timeouts','nda_error_details')}}
 result['validation_failures'].append(item)
 patterns.update(row.get('nda_cq_snapshot_patterns',{}));stages.update(row.get('wait_timeout_stage_counts',{}))
 for key in ('rows','hidden_bad_rows','weights_bad_rows','identity_bad_rows'):
  fields[key]+=row.get('output_fields',{}).get(key,0)
result['nda_cq_snapshot_patterns']=dict(patterns);result['wait_timeout_stage_counts']=dict(stages)
result['output_field_totals']=dict(fields)
result['occupancy_observations']={}
for phase in ('initialized','completed'):
 path=case/('occupancy-'+phase+'.json')
 if path.is_file():
  row=json.loads(path.read_text())
  result['occupancy_observations'][phase]={key:row[key] for key in ('clean','worker_count','sample_start_epoch_ms','sample_end_epoch_ms')}
  result['occupancy_observations'][phase]['failed_device_checks']=[entry for entry in row['devices']
   if not entry['valid'] or entry.get('foreign_pids') or not entry.get('own_pid_present',False)]
result['foreign_processes_now']=[]
pids={pid for record in result['occupancy_observations'].values() for entry in record['failed_device_checks'] for pid in entry.get('foreign_pids',[])}
for pid in sorted(pids)[:32]:
 directory=Path('/proc')/str(pid)
 try:
  text=(directory/'stat').read_text();parts=text.rsplit(') ',1)[1].split()
  result['foreign_processes_now'].append({'pid':pid,'name':text.split(' (',1)[1].rsplit(') ',1)[0],
   'start':parts[19],'ppid':int(parts[1]),'executable_basename':(directory/'exe').resolve(strict=True).name})
 except OSError:result['foreign_processes_now'].append({'pid':pid,'exists':False})
result['controller_error_lines']=[]
if controller.is_file():
 text=controller.read_text(errors='replace')
 selected=[line.strip() for line in text.splitlines() if re.search(r'RuntimeError:|TimeoutError:|ValueError:|JSONDecodeError:|AssertionError:',line)]
 result['controller_error_lines']=[line[:500] for line in selected[:2]+selected[-2:]]
output=json.dumps(result,separators=(',',':'));assert len(output.encode())<24000
print(output)
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args.get('host')=='root@90.90.93.79' and set(args)<= {'host','rdma_percent'}
    percent=args.get('rdma_percent',32.5);assert percent in (0,32.5)
    label='bs512-full-nda0-urma-bs512-control-1' if percent==0 else 'bs512-full-nda32p5-urma-after-bs32-1'
    source=runpy.run_path(str(Path(__file__).with_name('failure.py')))['REMOTE']
    payload='import contextlib,io,json\ncaptured=io.StringIO()\nwith contextlib.redirect_stdout(captured):\n'+textwrap.indent(source,'    ')+'\nbase=json.loads(captured.getvalue())\n'+EXTRA
    ast.parse(payload)
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');assert ssh
    command=['python3','-I','-','/root/ubx-ep16-urma-904079d14f44',label]
    run=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
        'root@90.90.93.79',shlex.join(command)],input=payload.encode(),capture_output=True,timeout=100)
    Path('ep16-bs512-3sge79-nda'+('0' if percent==0 else '32p5')+'-saved-result.green.log').write_bytes(run.stdout+run.stderr)
    assert run.returncode==0,'saved result recovery failed; inspect retained log before further action'
    row=json.loads(run.stdout);assert row['saved_only'] and not row['npu_work_launched']
    output=json.dumps(row,separators=(',',':'));assert len(output.encode())<24000
    print(output)


if __name__=='__main__':main()
