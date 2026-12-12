"""Authorized cleanup on .61: /var/log files and unreferenced Docker images only."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess

PROBE = r'''from datetime import datetime,timezone
import json,os,pathlib,shutil,stat,subprocess,time
assert os.geteuid()==0
started=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
work=pathlib.Path('/home/hzy/test-runs')/('disk61-log-image-cleanup-'+started)
# Root may be full: create evidence only after clearing authorized log files.
r=dict(host='7.248.102.61',stage='cleanup_started',started_at_utc=datetime.now(timezone.utc).isoformat(),evidence_dir=str(work),authorized_scope=['/var/log regular log files','Docker images unreferenced by any container'],container_removal=False)
def save():
    if r['stage']=='cleanup_started':return
    work.mkdir(parents=True,exist_ok=True)
    (work/'state.json').write_text(json.dumps(r,indent=2))
def cmd(argv,timeout):
    try:
        p=subprocess.run(argv,capture_output=True,text=True,timeout=timeout)
        return dict(exit_code=p.returncode,stdout=p.stdout,stderr=p.stderr)
    except subprocess.TimeoutExpired:
        return dict(exit_code=None,timed_out=True)
def docker_ids(running=False):
    p=cmd(['docker','ps','-q' if running else '-aq','--no-trunc'],8)
    assert p['exit_code']==0,'Cannot verify Docker container inventory'
    return sorted(p['stdout'].split())
def du(path):
    p=cmd(['du','-sx','-B1',path],8)
    return int(p['stdout'].split()[0]) if p['exit_code']==0 else None
r['free_bytes_before']=shutil.disk_usage('/home/hzy').free
r['container_ids_before']=docker_ids()
r['running_container_ids_before']=docker_ids(True)
r['log_bytes_before']=du('/var/log');save()
# Do not traverse symlinks or nested mounts, including same-device bind mounts.
root=pathlib.Path('/var/log');assert root.is_dir() and not root.is_symlink()
device=root.stat().st_dev
mounts=set()
for line in pathlib.Path('/proc/self/mountinfo').read_text().splitlines():
    field=line.split()[4]
    for escaped,decoded in [('\\040',' '),('\\011','\t'),('\\012','\n'),('\\134','\\')]:field=field.replace(escaped,decoded)
    mounts.add(field)
counts=dict(deleted_files=0,symlinks_skipped=0,mounts_skipped=[],journal_files_skipped=0,errors=[])
journal=root/'journal'
if journal.is_dir() and not journal.is_symlink() and str(journal) not in mounts:
    for args in [['journalctl','--rotate'],['journalctl','--vacuum-size=1']]:
        p=cmd(args,12)
        if p['exit_code']!=0:counts['errors'].append(dict(action=args[-1],exit_code=p['exit_code']))
began=time.monotonic()
for directory,dirs,files in os.walk(root,followlinks=False):
    kept=[]
    for name in dirs:
        path=pathlib.Path(directory)/name
        try:
            s=path.lstat()
            if stat.S_ISLNK(s.st_mode):counts['symlinks_skipped']+=1
            elif str(path) in mounts or s.st_dev!=device:counts['mounts_skipped'].append(str(path))
            elif path==journal:pass # journald manages binary journals above
            else:kept.append(name)
        except OSError as e:counts['errors'].append(dict(path=str(path),error=type(e).__name__))
    dirs[:]=kept
    for name in files:
        if time.monotonic()-began>30:
            counts['errors'].append(dict(error='log_cleanup_time_limit'));dirs[:]=[];break
        path=pathlib.Path(directory)/name
        try:
            s=path.lstat()
            if stat.S_ISLNK(s.st_mode):counts['symlinks_skipped']+=1;continue
            if not stat.S_ISREG(s.st_mode):continue
            if str(path) in mounts or s.st_dev!=device:counts['mounts_skipped'].append(str(path));continue
            if name.endswith(('.journal','.journal~')):counts['journal_files_skipped']+=1;continue
            # Empty before unlinking so an open log handle does not retain old data.
            fd=os.open(path,os.O_WRONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            try:
                fs=os.fstat(fd)
                if (fs.st_ino,fs.st_dev)!=(s.st_ino,s.st_dev):raise RuntimeError('file_changed_during_cleanup')
                os.ftruncate(fd,0)
            finally:os.close(fd)
            path.unlink();counts['deleted_files']+=1
        except FileNotFoundError:pass
        except (OSError,RuntimeError) as e:
            if len(counts['errors'])<20:counts['errors'].append(dict(path=str(path),error=type(e).__name__))
r['log_cleanup']=counts;r['stage']='logs_processed';save()
# image prune retains images referenced by RUNNING OR STOPPED containers.
r['stage']='image_prune_started';save()
p=cmd(['docker','image','prune','--all','--force'],150)
(work/'image-prune.stdout.log').write_text(p.get('stdout',''))
(work/'image-prune.stderr.log').write_text(p.get('stderr',''))
r['image_prune']=dict(exit_code=p['exit_code'],timed_out=p.get('timed_out',False),summary=[line for line in p.get('stdout','').splitlines() if line.startswith('Total reclaimed space:')],deleted_record_count=sum(line.startswith('deleted:') for line in p.get('stdout','').splitlines()))
r['container_ids_after']=docker_ids();r['running_container_ids_after']=docker_ids(True)
r['container_inventory_unchanged']=r['container_ids_before']==r['container_ids_after']
r['running_containers_unchanged']=r['running_container_ids_before']==r['running_container_ids_after']
r['log_bytes_after']=du('/var/log');r['free_bytes_after']=shutil.disk_usage('/home/hzy').free
r['net_free_bytes_increase']=r['free_bytes_after']-r['free_bytes_before']
p=cmd(['docker','system','df','--format','{{json .}}'],15)
r['docker_disk_usage_after']=dict(exit_code=p['exit_code'],rows=p.get('stdout','').splitlines()[:4])
r['stage']='cleanup_complete';r['observed_at_utc']=datetime.now(timezone.utc).isoformat()
r['pass_']=r['image_prune']['exit_code']==0 and r['container_inventory_unchanged'] and r['running_containers_unchanged'] and not counts['errors']
save();print(json.dumps(r))
raise SystemExit(0 if r['pass_'] else 1)
'''

def main():
    compile(PROBE,'cleanup_disk61_remote','exec')
    source="import subprocess\np=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','-o','ProxyCommand=none','-o','ProxyJump=none','root@7.248.102.61','python3 -'],input="+repr(PROBE)+",capture_output=True,text=True,timeout=340)\nprint(p.stdout,end='')\nif p.returncode and not p.stdout.strip():\n import json; print(json.dumps(dict(stage='remote_cleanup_failed_before_summary',exit_code=p.returncode,error_excerpt=p.stderr.splitlines()[-10:])))\nraise SystemExit(p.returncode)\n"
    candidate=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(candidate) if candidate.is_file() else shutil.which('ssh')
    work=Path('D:/7_server_check/crose-zone/disk61-cleanup-948612e9')/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    work.mkdir(parents=True,exist_ok=True)
    p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','-p','8120','root@7.221.134.132','python3 -'],input=source,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=355)
    (work/'stdout.json').write_text(p.stdout,encoding='utf-8');(work/'stderr.log').write_text(p.stderr,encoding='utf-8')
    if p.stdout.strip():
        result=json.loads(p.stdout);result['pc_state_path']=str(work/'stdout.json');print(json.dumps(result))
    raise SystemExit(p.returncode)

if __name__=='__main__':main()
