import json,os,subprocess
from pathlib import Path
worktree=Path('D:/workspace/TileXR/.worktrees/pr271-green-assessment-81bb1db4')
entry=worktree/'tools/tssh/tssh.cmd'
print(json.dumps({'collection':'transport diagnostic; probe failure is an observation, not test success','worktree_exists':worktree.exists(),'tssh_exists':entry.exists()}))
if entry.exists():
    cmd=[os.environ.get('COMSPEC','cmd.exe'),'/d','/c',str(entry),'-C','green-daf-assessment','--connect-timeout','8','--timeout','15','--','hostname']
    try:
        r=subprocess.run(cmd,capture_output=True,timeout=40)
        print(json.dumps({'probe':'tssh hostname','probe_exit_code':r.returncode,'stdout':r.stdout.decode('utf-8',errors='replace')[:3500],'stderr':r.stderr.decode('utf-8',errors='replace')[:2500]}))
    except Exception as e:print(json.dumps({'probe_error_type':type(e).__name__,'detail':str(e)[:1000]}))
print(json.dumps({'collection_status':'completed','npu_tests_launched':False}))
