"""Read-only follow-up: resolve backup directory and Docker deletion candidates."""
import audit_disk61 as runner

runner.PROBE = r'''from datetime import datetime,timezone
import json,os,pathlib,shutil,subprocess,time
result=dict(host='7.248.102.61',probe_stage='disk_cleanup_candidates_readonly',observed_at_utc=datetime.now(timezone.utc).isoformat(),files_deleted=False,processes_signalled=False)
def command(argv,timeout=12):
    try:
        p=subprocess.run(argv,capture_output=True,text=True,timeout=timeout)
        return dict(exit_code=p.returncode,stdout=p.stdout)
    except subprocess.TimeoutExpired as e:
        s=e.stdout or '';return dict(exit_code=None,timed_out=True,stdout=s.decode(errors='replace') if isinstance(s,bytes) else s)
def usage(path,depth,timeout):
    p=command(['du','-x','-B1','--max-depth='+str(depth),path],timeout)
    rows=[]
    for line in p.pop('stdout').splitlines():
        a=line.split('\t',1)
        if len(a)==2 and a[0].isdigit():rows.append(dict(bytes=int(a[0]),path=a[1]))
    return dict(scope=path,**p,rows=sorted(rows,key=lambda x:x['bytes'],reverse=True)[:35])
backup='/mnt/share-local-before-dtfs'
result['backup_breakdown']=usage(backup,2,40)
result['log_breakdown']=usage('/var/log/ascend_log',2,8)
result['varlib_breakdown']=usage('/var/lib',1,12)
p=command(['findmnt','--json','--list','-o','TARGET,SOURCE,FSTYPE'],5)
result['mounts']=json.loads(p['stdout']) if p['exit_code']==0 else dict(exit_code=p['exit_code'])
# Parse Docker metadata, never export environment variables or container commands.
p=command(['docker','ps','-aq'],6);ids=p['stdout'].split();assert p['exit_code']==0
containers=[]
if ids:
    p=command(['docker','inspect','--size']+ids,25);assert p['exit_code']==0
    for c in json.loads(p['stdout']):
        containers.append(dict(id=c['Id'][:12],name=c['Name'].lstrip('/'),image_id=c.get('Image','')[:24],status=c['State']['Status'],created=c.get('Created'),finished_at=c['State'].get('FinishedAt'),size_rw=c.get('SizeRw'),mounts=[dict(source=m.get('Source'),destination=m.get('Destination'),type=m.get('Type')) for m in c.get('Mounts',[])]))
result['container_count']=len(containers)
result['containers']=sorted(containers,key=lambda c:c.get('size_rw') or 0,reverse=True)[:20]
result['other_running_containers']=[c for c in containers if c['status']=='running' and c not in result['containers']]
result['stopped_container_rw_bytes']=sum(c.get('size_rw') or 0 for c in containers if c['status']!='running')
result['backup_container_mount_references']=[dict(id=c['id'],name=c['name'],status=c['status'],mount=m) for c in containers for m in c['mounts'] if m.get('source') and (m['source'].startswith(backup) or backup.startswith(m['source'].rstrip('/')+'/'))]
p=command(['docker','system','df','-v'],18)
lines=p['stdout'].splitlines();start=next((i for i,l in enumerate(lines) if l.startswith('REPOSITORY')),None)
result['docker_image_usage']=dict(exit_code=p['exit_code'],timed_out=p.get('timed_out',False),rows=lines[start:start+9] if start is not None else [])
# Identify direct process path references without exporting command lines.
targets=[backup,'/tmp/ep64-r207-pod016-2M70Ih2D','/var/tmp/deepep-test-r207-fydzY3or']
refs=[];began=time.monotonic();truncated=False
for proc in pathlib.Path('/proc').iterdir():
    if not proc.name.isdigit():continue
    if time.monotonic()-began>5:truncated=True;break
    try:
        paths=[proc/'cwd',proc/'exe']
        paths.extend((proc/'fd').iterdir())
        for p in paths:
            if time.monotonic()-began>5:truncated=True;break
            try:
                link=os.readlink(p)
                if any(link==t or link.startswith(t+'/') for t in targets):
                    refs.append(dict(pid=int(proc.name),kind='fd' if p.parent.name=='fd' else p.name,path=link))
            except OSError:pass
            if len(refs)>=30:truncated=True;break
    except OSError:pass
    if truncated:break
result['process_path_references']=dict(rows=refs,truncated=truncated,note='Snapshot only; no references does not establish that files are unneeded.')
# Bounded shallow listing avoids the Docker traversal exhausting the earlier scan.
rows=[]
for entry in pathlib.Path(backup).iterdir():
    try:
        s=entry.lstat();rows.append(dict(path=str(entry),directory=entry.is_dir(),symlink=entry.is_symlink(),bytes=s.st_size,mtime_epoch=int(s.st_mtime)))
    except OSError:pass
result['backup_top_entries']=rows[:40]
d=shutil.disk_usage('/home/hzy');result['free_bytes']=d.free
print(json.dumps(result))
'''

if __name__ == '__main__':
    compile(runner.PROBE, 'disk61_candidate_probe', 'exec')
    runner.main()
