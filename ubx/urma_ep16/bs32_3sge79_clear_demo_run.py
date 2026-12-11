"""Verify saved demo identities, clear that exact cohort, and continue the not-yet-started BS32 test."""
import argparse
import ast
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args_file=parser.parse_args().args_file.resolve();args=json.loads(args_file.read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79' and args['bs']==32 and args['revision']=='904079d14f44ad990b995f453849021d4f528d25'
    cwd=Path.cwd().resolve();session='85a94db2-3a94-40ae-9a34-715a35632a19'
    roots=[p for p in (cwd,*cwd.parents) if p.name==session and (p/'runs').is_dir()];assert len(roots)==1
    paths=[roots[0]/'runs/ep16-urma3sge-bs32-server79-current-occupants/1/execution/urma-ep16-occupancy.green.log',
           roots[0]/'urma-ep16-occupancy.green.log']
    paths=[p for p in paths if p.is_file()];assert paths
    saved=json.loads(paths[0].read_text());expected_pids={183461,183540,183615,183716,183811,183886,183965,184034}
    identities={}
    for key in ('first','second'):
        sample=saved[key]
        assert {pid for row in sample['devices'] for pid in row.get('pids',[])}==expected_pids
        assert all(row['state']!='unknown' for row in sample['devices'])
        rows={chain[0]['pid']:chain[0] for chain in sample['chains']}
        assert set(rows)==expected_pids and all(row['name']=='rdma_demo' for row in rows.values())
        current={str(pid):row['start'] for pid,row in rows.items()}
        if identities:assert identities==current
        identities=current
    known={183461:'9967021',183540:'9967070',183615:'9967119',183716:'9967166',183811:'9967214'}
    assert all(identities[str(pid)]==stamp for pid,stamp in known.items())
    namespace=runpy.run_path(str(Path(__file__).with_name('occupancy.py')))
    parts=namespace['REMOTE'].split('first=sample();');assert len(parts)==2
    payload=parts[0]+Path(__file__).with_name('bs32_3sge79_clear_demo_remote.py').read_text();ast.parse(payload)
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');assert ssh
    command=[ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',args['host'],
             shlex.join(['python3','-I','-',json.dumps({'identities':identities},separators=(',',':'))])]
    cleanup=subprocess.run(command,input=payload.encode(),capture_output=True,timeout=150)
    Path('ep16-bs32-3sge79-demo-cleanup.green.log').write_bytes(cleanup.stdout+cleanup.stderr)
    if cleanup.returncode:
        try:detail=json.loads(cleanup.stdout)
        except ValueError:detail={'error':cleanup.stderr.decode(errors='replace')[-1400:]}
        raise RuntimeError('targeted demo cleanup failed; no test launched; '+json.dumps(detail,separators=(',',':')))
    cleared=json.loads(cleanup.stdout);assert cleared['cleanup_completed'] and cleared['ready']
    # Keep this attempt's logs and trace separate from the two earlier preparation failures.
    output=Path.cwd()/'ep16-bs32-3sge79-after-demo-clear';output.mkdir(exist_ok=False)
    run=subprocess.run([sys.executable,str(Path(__file__).with_name('bs32_3sge79.py').resolve()),
                        '--args-file',str(args_file)],cwd=output,capture_output=True,timeout=2650)
    (output/'controller.green.log').write_bytes(run.stdout+run.stderr)
    if run.returncode:raise RuntimeError('BS32 after cleanup failed; inspect saved effects before retry; '+run.stderr.decode(errors='replace')[-2200:])
    result=json.loads(run.stdout);assert result['test_passed']
    result['cleanup']={key:cleared[key] for key in ('cleanup_completed','ready','signals','completed_epoch_ms')}
    text=json.dumps(result,separators=(',',':'));assert len(text.encode())<18000
    print(text)


if __name__=='__main__':main()
