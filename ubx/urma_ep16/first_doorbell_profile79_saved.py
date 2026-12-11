"""Read the failed server79 doorbell-profile batch; never launch, signal, or modify server resources."""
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

ROOT='/root/ubx-ep16-urma-7c51d6bb10e2'
LABEL='bs512-full-nda32p5-urma-first-doorbell-profile-1'
EXTRA=r'''
import socket
assert socket.gethostname()=='root-79'
assert str(root)=='/root/ubx-ep16-urma-7c51d6bb10e2' and label=='bs512-full-nda32p5-urma-first-doorbell-profile-1'
receipt=root/(label+'-receipt.json');row=json.loads(receipt.read_text())
result=dict(host='root@90.90.93.79',saved_only=True,npu_work_launched=False,signals_sent=0,
            evidence=str(case),receipt={key:row.get(key) for key in
            ('phase','error','test_passed','verified_rounds_per_rank','provenance','boot_id','rdma_percent','nda_stage_tokens','nda_provider_selection_log_count','worker_error_patterns','idle_prechecks')},
            summary_exists=base['summary'],trace_exists=base['trace'],active_own_processes=base['active'],
            validation_failures=base['validation_failures'],invalid_validation_files=base['invalid_validation_files'],
            occupancy_observations={},event_files=[],cleanup_receipts=[])
for phase in ('initialized','completed'):
 path=case/('occupancy-'+phase+'.json')
 if path.is_file():
  saved=json.loads(path.read_text())
  result['occupancy_observations'][phase]={key:saved[key] for key in ('clean','worker_count','sample_start_epoch_ms','sample_end_epoch_ms')}
  result['occupancy_observations'][phase]['foreign_pids']=sorted({pid for entry in saved['devices'] for pid in entry.get('foreign_pids',[])})
for rank in range(16):
 directory=case/f'rank{rank}';events=directory/'events.bin'
 result['event_files'].append(dict(rank=rank,exists=events.is_file(),bytes=events.stat().st_size if events.is_file() else None))
for path in sorted(root.glob(label+'-*-cleanup.json')):
 saved=json.loads(path.read_text());result['cleanup_receipts'].append(dict(phase=saved['phase'],signal_count=len(saved['signals'])))
result['controller']=base['controller']
output=json.dumps(result,separators=(',',':'));assert len(output.encode())<24000
print(output)
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))=={'host':'root@90.90.93.79'}
    source=runpy.run_path(str(Path(__file__).with_name('failure.py')))['REMOTE']
    payload='import contextlib,io,json\ncaptured=io.StringIO()\nwith contextlib.redirect_stdout(captured):\n'+textwrap.indent(source,'    ')+'\nbase=json.loads(captured.getvalue())\n'+EXTRA
    ast.parse(payload)
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');assert ssh
    command=['python3','-I','-',ROOT,LABEL]
    run=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
        'root@90.90.93.79',shlex.join(command)],input=payload.encode(),capture_output=True,timeout=100)
    Path('ep16-bs512-3sge79-first-doorbell-profile-saved.green.log').write_bytes(run.stdout+run.stderr)
    assert run.returncode==0,'read-only recovery failed; saved green log retained'
    result=json.loads(run.stdout);assert result['saved_only'] and not result['npu_work_launched']
    print(json.dumps(result,separators=(',',':')))


if __name__=='__main__':main()
