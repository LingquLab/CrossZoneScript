# Copyright (c) 2026 TileXR Project.
# Fresh read-only recovery evidence before resuming the explicitly cancelled fifth iteration.
import ast
import base64
import datetime
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import time
import zlib
from source_check import BASE, CONTROLLER_SHA

def main():
    task='glm52-prefill-resume-reconcile'
    pause=json.loads((BASE/'glm52-prefill-pause-verify-1.json').read_text())
    assert pause['pause_confirmed'] is True
    receipt=json.loads((BASE/'glm52-prefill-download-weights-5-receipt.json').read_text())
    previous=json.loads((BASE/'glm52-prefill-download-weights-5.json').read_text())
    assert previous['verified_files']==54 and previous['verified_bytes']==183954536012
    report={'task_id':task,'iteration':1,'read_only':True,'kernel_launch_requested':False,'status':'FAIL',
            'subject_task':'glm52-prefill-download-weights','subject_iteration':5,
            'observed_unix':time.time(),'windows_free_gib':round(shutil.disk_usage(BASE).free/2**30,2),
            'saved_checkpoint':previous,'caches':[]}
    try:
        pid=receipt['pid']
        assert isinstance(pid,int) and pid>0
        query="$p=Get-CimInstance Win32_Process -Filter 'ProcessId = PID'; if ($null -eq $p) { Write-Output 'null' } else { [pscustomobject]@{CreatedUtc=([datetime]$p.CreationDate).ToUniversalTime().ToString('o');CommandLine=$p.CommandLine} | ConvertTo-Json -Compress }".replace('PID',str(pid))
        process=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',query],capture_output=True,text=True,timeout=15)
        assert process.returncode==0
        observed=json.loads(process.stdout)
        matches=False
        if observed:
            created=datetime.datetime.fromisoformat(observed['CreatedUtc'].replace('Z','+00:00')).timestamp()
            matches='download_weights_routes.py' in (observed.get('CommandLine') or '') and receipt['started_unix']-300<=created<=receipt['started_unix']+5
        report['previous_controller_present']=matches
        assert not matches
        names=list(previous['active'])
        assert len(names)==3
        for name in names:
            token=hashlib.sha256(name.encode()).hexdigest()
            cache=BASE/'glm52-weight-cache-3'/(token+'.partial')
            record=BASE/'glm52-weight-cache-3'/(token+'.chunks.json')
            entry={'name':name,'exists':cache.is_file(),'bytes':cache.stat().st_size if cache.is_file() else None,
                   'chunk_record_exists':record.is_file()}
            if record.is_file():
                data=json.loads(record.read_text())
                entry.update({'identity':data['identity'],'completed_chunks':len(data['chunks'])})
            report['caches'].append(entry)
        code=(BASE/'profile50_0b522264_controller_v1.py').read_bytes()
        assert hashlib.sha256(code).hexdigest()==CONTROLLER_SHA
        settings={}
        for node in ast.parse(code).body:
            if isinstance(node,ast.Assign):
                for target in node.targets:
                    if isinstance(target,ast.Name) and target.id in ('HOST','KEY'):
                        settings[target.id]=ast.literal_eval(node.value)
        remote=Path(__file__).with_name('inspect_paused_download_remote.py').read_bytes()
        compile(remote,'inspect-paused-upload','exec')
        encoded=base64.b64encode(zlib.compress(remote,9)).decode()
        launcher='import base64,zlib;exec(zlib.decompress(base64.b64decode('+repr(encoded)+')))'
        command=['ssh','-T','-n','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=no',
                 '-o','ConnectTimeout=10','-o','ServerAliveInterval=10','-o','ServerAliveCountMax=3',
                 '-i',settings['KEY'],'-p','31815',settings['HOST'],
                 'python3 -c '+shlex.quote(launcher)+' '+shlex.quote(json.dumps(names))]
        process=subprocess.run(command,capture_output=True,text=True,timeout=300)
        (BASE/(task+'-1.stdout')).write_text(process.stdout)
        (BASE/(task+'-1.stderr')).write_text(process.stderr)
        report['ssh_exit_code']=process.returncode
        if process.stdout:report['remote']=json.loads(process.stdout)
        assert process.returncode==0
        report['status']='PASS'
    except Exception as error:report['error_class']=type(error).__name__
    (BASE/(task+'-1.json')).write_text(json.dumps(report))
    output=json.dumps(report)
    assert len(output.encode())<30000
    print(output)
    return 0 if report['status']=='PASS' else 1

if __name__=='__main__':raise SystemExit(main())
