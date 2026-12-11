"""Verify and place the passing post-reboot final trace in green's standard result-trace directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import uuid

SESSION='85a94db2-3a94-40ae-9a34-715a35632a19'
TASK='ep16-urma3sge-bs512-server79-post-reboot-rdma'
REVISION='904079d14f44ad990b995f453849021d4f528d25'
EXPECTED='0d0c51c91b582e13ad84ee1452012653a059cfc4ea868d396bd764c6c016ad7b'
RESULTS='ep16-bs512-3sge79-post-reboot-attempt1-results'


def sha256(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block)
    return digest.hexdigest()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))=={'host':'root@90.90.93.79'}
    assert os.name=='nt','this collection entry is intended for the green Windows host'
    cwd=Path.cwd().resolve()
    roots=[p for p in (cwd,*cwd.parents) if p.name==SESSION and (p/'runs').is_dir()];assert len(roots)==1
    session=roots[0];execution=session/'runs'/TASK/'1/execution'
    candidates=[session/RESULTS/'dispatch.last.trace.json',execution/RESULTS/'dispatch.last.trace.json']
    if execution.is_dir():candidates.extend(p for p in execution.rglob('dispatch.last.trace.json') if p.parent.name==RESULTS)
    found=list(dict.fromkeys(p for p in candidates if p.is_file()))
    assert len(found)<=8
    source=next((p for p in found if sha256(p)==EXPECTED),None)
    destination=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')/'server79'/REVISION[:7]
    destination.mkdir(parents=True,exist_ok=True)
    target=destination/'bs512-urma-nda32p5-post-reboot-attempt1.last.trace.json'
    method='existing green copy'
    if target.exists():
        assert sha256(target)==EXPECTED,'destination contains different data; preserve it and inspect'
        method='verified destination already present'
    else:
        partial=target.with_name(target.name+'.'+uuid.uuid4().hex+'.part')
        if source is not None:shutil.copy2(source,partial)
        else:
            method='SCP from server79'
            win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/scp.exe'
            scp=str(win) if win.exists() else shutil.which('scp');assert scp
            remote='/root/ubx-ep16-urma-'+REVISION[:12]+'/bs512-full-nda32p5-urma-post-reboot-1/dispatch.last.trace.json'
            command=[scp,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
                     'root@90.90.93.79:'+remote,str(partial)]
            copied=subprocess.run(command,capture_output=True,timeout=240)
            Path('ep16-post-reboot-trace79-copy.green.log').write_bytes(copied.stdout+copied.stderr)
            assert copied.returncode==0,'SCP failed; partial file and green log retained'
        assert sha256(partial)==EXPECTED,'trace checksum mismatch; source and partial retained'
        partial.replace(target)
    assert target.stat().st_size<256*1024*1024
    trace=json.loads(target.read_bytes());events=trace['traceEvents']
    dispatch={(event['pid'],event['tid']) for event in events if event.get('name')=='Dispatch'}
    assert dispatch=={(rank,core) for rank in range(16) for core in range(56)}
    assert {event['pid'] for event in events if event.get('name')=='Round barrier'}==set(range(16))
    internal=sum(event.get('cat')=='internal' for event in events);assert internal>0
    result={'collected':True,'host':'root@90.90.93.79','revision':REVISION,'bs':512,'rdma_percent':32.5,
            'post_reboot':True,'round':59,'method':method,'local_trace':str(target),
            'trace_sha256':EXPECTED,'trace_verified':True,'trace_bytes':target.stat().st_size,
            'dispatch_tracks':len(dispatch),'internal_events':internal,'npu_work_launched':False}
    receipt=target.with_name(target.name.replace('.last.trace.json','.collection-receipt.json'))
    receipt.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,separators=(',',':')))


if __name__=='__main__':main()
