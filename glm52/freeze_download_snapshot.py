# Copyright (c) 2026 TileXR Project.
# Freeze disjoint helper assignments only after the full-download controller has stopped.
import ast
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import time
import zlib
from source_check import BASE,CONTROLLER_SHA

def main():
    task='glm52-prefill-three-part-snapshot'
    result={'task_id':task,'iteration':1,'read_only':True,'kernel_launch_requested':False,
            'status':'WAITING','observed_unix':time.time()}
    query="$p=@(Get-CimInstance Win32_Process | Where-Object { ($_.Name -like 'python*.exe') -and ($_.CommandLine -like '*download_weights_resume_hosts.py*') -and ($_.CommandLine -like '*f0e03742-61af-4968-8255-dd9e999ca12e*') } | ForEach-Object { $_.ProcessId }); ConvertTo-Json -InputObject $p -Compress"
    process=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',query],capture_output=True,text=True,timeout=20)
    assert process.returncode==0
    controllers=json.loads(process.stdout)
    result['matching_windows_controllers']=controllers
    latest=BASE/'glm52-prefill-download-weights-7.json'
    state=json.loads(latest.read_text()) if latest.is_file() else None
    if state:
        result['last_checkpoint']={key:state[key] for key in ['status','verified_files','verified_bytes','upload_port','active','updated_unix'] if key in state}
    selected=state.get('upload_port',31815) if state else 31815
    if not controllers:
        code=(BASE/'profile50_0b522264_controller_v1.py').read_bytes()
        assert hashlib.sha256(code).hexdigest()==CONTROLLER_SHA
        settings={}
        for node in ast.parse(code).body:
            if isinstance(node,ast.Assign):
                for target in node.targets:
                    if isinstance(target,ast.Name) and target.id in ('HOST','KEY'):
                        settings[target.id]=ast.literal_eval(node.value)
        source=Path(__file__).with_name('snapshot_three_parts_remote.py').read_bytes()
        encoded=base64.b64encode(zlib.compress(source,9)).decode()
        launcher='import base64,zlib;exec(zlib.decompress(base64.b64decode('+repr(encoded)+')))'
        def probe(port):
            row={'port':port,'status':'UNKNOWN'}
            try:
                command=['ssh','-T','-n','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=no',
                         '-o','ConnectTimeout=20','-i',settings['KEY'],'-p',str(port),settings['HOST'],
                         'python3 -c '+shlex.quote(launcher)]
                process=subprocess.run(command,capture_output=True,text=True,timeout=60)
                (BASE/(task+'-'+str(port)+'.stderr')).write_text(process.stderr)
                row['ssh_exit_code']=process.returncode
                if process.returncode==0:row.update({'status':'PASS','result':json.loads(process.stdout)})
            except Exception as error:row['error_class']=type(error).__name__
            return row
        with ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(probe,[selected,31414 if selected==31815 else 31815]))
        result['hosts']=rows
        chosen=next((row for row in rows if row['status']=='PASS' and not row['result']['matching_upload_receivers']),None)
        # Confirm the selected upload host too, whenever the interrupted controller had claimed it.
        selected_stopped=not state or any(row['port']==selected and row['status']=='PASS' and not row['result']['matching_upload_receivers'] for row in rows)
        if chosen and selected_stopped:
            numbers=chosen['result']['completed_main_shards']
            result.update({'status':'READY','completed_main_shards':numbers,
                           'remaining_main_shards':sorted(set(range(1,100))-set(numbers)),
                           'snapshot_port':chosen['port'],'partial_uploads':chosen['result']['partial_uploads'],
                           'complete_auxiliary_files':chosen['result']['complete_auxiliary_files']})
    (BASE/(task+'-1.json')).write_text(json.dumps(result))
    output=json.dumps(result)
    assert len(output.encode())<25000
    print(output)
    return 0

if __name__=='__main__':raise SystemExit(main())
