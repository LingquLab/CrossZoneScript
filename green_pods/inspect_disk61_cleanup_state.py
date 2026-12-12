"""Read saved cleanup outcome and current state; never repeat cleanup actions."""
import audit_disk61 as runner

runner.PROBE = r'''from datetime import datetime,timezone
import json,pathlib,shutil,subprocess
r=dict(host='7.248.102.61',observed_at_utc=datetime.now(timezone.utc).isoformat(),read_only=True,cleanup_repeated=False)
root=pathlib.Path('/home/hzy/test-runs')
paths=sorted(root.glob('disk61-log-image-cleanup-*/state.json'),key=lambda p:p.stat().st_mtime,reverse=True)[:2]
r['saved_states']=[]
for p in paths:
    try:r['saved_states'].append(dict(path=str(p),state=json.loads(p.read_text())))
    except (OSError,ValueError) as e:r['saved_states'].append(dict(path=str(p),error=type(e).__name__))
def cmd(argv,timeout=10):
    try:
        p=subprocess.run(argv,capture_output=True,text=True,timeout=timeout)
        return dict(exit_code=p.returncode,stdout=p.stdout)
    except subprocess.TimeoutExpired:return dict(exit_code=None,timed_out=True)
p=cmd(['du','-x','-B1','--max-depth=1','/var/log'])
r['log_usage']=dict(exit_code=p['exit_code'],rows=p.get('stdout','').splitlines()[:25])
p=cmd(['docker','system','df','--format','{{json .}}'],20)
r['docker_disk_usage']=dict(exit_code=p['exit_code'],rows=p.get('stdout','').splitlines()[:4])
p=cmd(['docker','ps','--format','{{.ID}} {{.Names}} {{.Status}}'])
r['running_containers']=dict(exit_code=p['exit_code'],rows=p.get('stdout','').splitlines()[:10])
r['active_image_prune_pids']=[]
for proc in pathlib.Path('/proc').iterdir():
    if not proc.name.isdigit():continue
    try:
        args=(proc/'cmdline').read_bytes().split(b'\0')
        if args and pathlib.PurePath(args[0].decode(errors='replace')).name=='docker' and b'image' in args and b'prune' in args:r['active_image_prune_pids'].append(int(proc.name))
    except OSError:pass
r['free_bytes']=shutil.disk_usage('/home/hzy').free
if paths:
    work=paths[0].parent
    r['prune_saved_stdout_summary']=[line for line in (work/'image-prune.stdout.log').read_text().splitlines() if line.startswith('Total reclaimed space:')] if (work/'image-prune.stdout.log').is_file() else []
    r['prune_saved_error_excerpt']=(work/'image-prune.stderr.log').read_text().splitlines()[-8:] if (work/'image-prune.stderr.log').is_file() else []
print(json.dumps(r))
'''

if __name__=='__main__':
    compile(runner.PROBE,'inspect_cleanup_state','exec')
    runner.main()
