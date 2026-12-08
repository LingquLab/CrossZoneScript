"""生成暂停状态的夜间启动器、日志包装和Windows计划任务入口；注册任务不等于启动。"""
import json
from pathlib import Path
import sys

STARTER = '''import argparse,hashlib,json,pathlib,subprocess,sys,time
p=argparse.ArgumentParser();p.add_argument('--start',action='store_true');p.add_argument('--resume-run-id');args=p.parse_args()
root=pathlib.Path(__file__).resolve().parent
state=json.loads((root/'summary.json').read_text());assert state['status']=='PREPARED_PAUSED'
for name,sha in state['runner_sha256'].items():assert hashlib.sha256((root/'runner'/name).read_bytes()).hexdigest()==sha
if not args.start:print('PREPARED_PAUSED: 320 cases (Dispatch312 + burst8); no NPU or monitor started');raise SystemExit(0)
settings=json.loads((root/'start-args.json').read_text());settings['run_id']='pod94-nightly-'+time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())
if args.resume_run_id:settings['resume_run_id']=args.resume_run_id
config=root/(settings['run_id']+'.json');config.write_text(json.dumps(settings,indent=2))
(root/'current-run.json').write_text(json.dumps({'run_id':settings['run_id']}))
raise SystemExit(subprocess.call([sys.executable,str(root/'runner/pod_run_all_nightly.py'),'--args-file',str(config)],cwd=root.parent))
'''

SCHEDULED = '''import ctypes,json,pathlib,subprocess,sys
root=pathlib.Path(__file__).resolve().parent
request=root/'next-start.json'
settings=json.loads(request.read_text()) if request.is_file() else {}
request.unlink(missing_ok=True)
command=[sys.executable,str(root/'start-nightly.py'),'--start']
if settings.get('resume_run_id'):command+=['--resume-run-id',settings['resume_run_id']]
ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
try:
 with (root/'scheduled-console.log').open('ab') as log:
  result=subprocess.run(command,cwd=root.parent,stdout=log,stderr=subprocess.STDOUT)
finally:ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
raise SystemExit(result.returncode)
'''

SCHEDULER = '''import argparse,json,pathlib,re,subprocess,sys
root=pathlib.Path(__file__).resolve().parent
meta=json.loads((root/'scheduler-config.json').read_text())
p=argparse.ArgumentParser();g=p.add_mutually_exclusive_group();g.add_argument('--register',action='store_true');g.add_argument('--start',action='store_true');g.add_argument('--stop',action='store_true');p.add_argument('--resume-run-id');args=p.parse_args()
if args.resume_run_id:assert args.start and re.fullmatch('[A-Za-z0-9_.-]{1,60}',args.resume_run_id),'INVALID_RESUME_REQUEST'
if args.stop:
 current=json.loads((root/'current-run.json').read_text());run=root.parent/('all-nightly-'+current['run_id']);run.mkdir(exist_ok=True);(run/'stop.requested').touch()
 print(json.dumps({'status':'STOP_REQUESTED','run_id':current['run_id']}));raise SystemExit(0)
def q(s):return "'"+str(s).replace("'","''")+"'"
code='$name='+q(meta['task_name'])+'; '
if args.register:
 code+="$existing=Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue; if($existing -and ($existing.State -eq 'Running' -or $existing.Description -ne "+q(meta['description'])+")){throw 'TASK_OWNERSHIP_OR_RUNNING'}; "
 code+='$action=New-ScheduledTaskAction -Execute '+q(sys.executable)+' -Argument '+q('"'+str(root/'run-scheduled.py')+'"')+' -WorkingDirectory '+q(root.parent)+'; '
 code+='$principal=New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited; '
 code+='$settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 9) -MultipleInstances IgnoreNew; '
 code+='Register-ScheduledTask -TaskName $name -Action $action -Principal $principal -Settings $settings -Description '+q(meta['description'])+' -Force | Out-Null; '
if args.start:
 code+="$existing=Get-ScheduledTask -TaskName $name -ErrorAction Stop; if($existing.State -eq 'Running'){throw 'TASK_ALREADY_RUNNING'}; "
 code+='Set-Content -LiteralPath '+q(root/'next-start.json')+' -Encoding Ascii -Value '+q(json.dumps({'resume_run_id':args.resume_run_id}))+'; '
 code+='Start-ScheduledTask -TaskName $name; '
code+='$task=Get-ScheduledTask -TaskName $name -ErrorAction Stop; @{task_name=$task.TaskName;state=[string]$task.State;trigger_count=@($task.Triggers | Where-Object { $null -ne $_ }).Count}|ConvertTo-Json -Compress'
p=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',code],capture_output=True,text=True,timeout=30)
(root/'scheduler-command.log').write_text(p.stdout+p.stderr)
assert p.returncode==0,'SCHEDULER_COMMAND_FAILED'
print(p.stdout.strip())
'''


STATUS = '''import json,pathlib,sys
root=pathlib.Path(__file__).resolve().parent;sys.path.insert(0,str(root/'runner'))
from nightly_status import read_status
print(json.dumps(read_status(root),ensure_ascii=False,indent=2))
'''


def write_launchers(work, revision, controller, common):
    settings=dict(common,start=True,controller_revision=controller,case_timeout_seconds=120,
                  retry_failed=1,max_wall_seconds=28800)
    (work/'start-args.json').write_text(json.dumps(settings,indent=2))
    for name,body in [('start-nightly.py',STARTER),('run-scheduled.py',SCHEDULED),('scheduler.py',SCHEDULER),('status-nightly.py',STATUS)]:
        compile(body,name,'exec');(work/name).write_text(body)
    task_name='TileXR-86d5bed9-Dispatch-'+revision[:12]
    (work/'scheduler-config.json').write_text(json.dumps(dict(task_name=task_name,
        description='TileXR session 86d5bed9-315b-458c-a62c-ea3ca0b4ce55 revision '+revision)))
    (work/'run-nightly.cmd').write_text('@echo off\r\n"'+str(sys.executable)+'" "'+str(work/'scheduler.py')+'" --register\r\nif errorlevel 1 exit /b 1\r\n"'+str(sys.executable)+'" "'+str(work/'scheduler.py')+'" --start %*\r\n')
    (work/'status-nightly.cmd').write_text('@echo off\r\n\"'+str(sys.executable)+'\" \"'+str(work/'status-nightly.py')+'\"\r\n')
    return task_name
