"""接在镜像导出脚本后执行；只替换本轮57节点的sleep容器。"""
canonical=root/'image-rootfs'
canonical_marker=root/'image-rootfs.json'
local=pathlib.Path('/run/tilexr-pr3-green64/node57')
bundle=local/'bundle'
cid='pr3-green64-20261212-57'
runtime=['/usr/bin/runc','--root','/run/tilexr-pr3-green64/state']
config=json.loads((bundle/'config.json').read_text())
annotations=config.get('annotations',{})
assert annotations.get('com.codex.pr3.image')==expected
assert annotations.get('com.codex.pr3.candidate')==state['candidate']
assert annotations.get('com.codex.pr3.host')=='7.248.102.57'
assert annotations.get('com.codex.pr3.work')==str(root/'work')
assert config['root']['path']==str(canonical)
assert canonical.is_dir() and not canonical.is_symlink()
assert json.loads(canonical_marker.read_text())['image_id']==expected
assert json.loads(marker.read_text())['exclusion_version']=='anchored-v2'
for relative in [str(root/'work').lstrip('/'),'var/log']:
    current=rootfs
    for component in pathlib.PurePosixPath(relative).parts:
        current=current/component
        assert not current.is_symlink(),'mountpoint_symlink'
        current.mkdir(exist_ok=True)
# runc给出的host PID列表必须只有本轮sleep，任何额外worker均停止操作。
current=json.loads(run(runtime+['state',cid]))
assert current['status']=='running' and pathlib.Path(current['bundle'])==bundle
pids=json.loads(run(runtime+['ps','--format','json',cid]))
assert pids==[current['pid']],dict(unexpected_container_processes=pids)
cmdline=(pathlib.Path('/proc')/str(current['pid'])/'cmdline').read_bytes().split(b'\0')
assert cmdline[:2]==[b'/bin/sleep',b'infinity'], 'container_is_not_owned_idle_sleep'
update('activating_repaired_rootfs',old_init_pid=current['pid'])
run(runtime+['kill',cid,'TERM'])
deadline=time.monotonic()+5
while time.monotonic()<deadline:
    current=json.loads(run(runtime+['state',cid]))
    if current['status']=='stopped':break
    time.sleep(0.2)
if current['status']!='stopped':
    assert json.loads(run(runtime+['ps','--format','json',cid]))==pids
    run(runtime+['kill',cid,'KILL'])
    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        current=json.loads(run(runtime+['state',cid]))
        if current['status']=='stopped':break
        time.sleep(0.2)
assert current['status']=='stopped','owned_container_stop_incomplete'
run(runtime+['delete',cid])
backup=root/('image-rootfs.bad-unanchored-'+uuid.uuid4().hex[:8])
canonical.rename(backup)
canonical_marker.rename(pathlib.Path(str(backup)+'.json'))
try:rootfs.rename(canonical)
except BaseException:
    backup.rename(canonical)
    pathlib.Path(str(backup)+'.json').rename(canonical_marker)
    raise
record=json.loads(marker.read_text());record.update(rootfs=str(canonical),defective_backup=str(backup))
canonical_marker.write_text(json.dumps(record,indent=2)+'\n')
runtime_record=json.loads((root/'image-runtime.anchored-v2.json').read_text())
runtime_record['rootfs']=str(canonical)
(root/'image-runtime.json').write_text(json.dumps(runtime_record,indent=2)+'\n')
with (local/'startup-repaired.log').open('wb') as log:
    result=subprocess.run(runtime+['run','--detach','--bundle',str(bundle),'--pid-file',str(local/'init.pid'),cid],stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,timeout=60)
assert result.returncode==0,'repaired_container_start_failed_see_local_log'
current=json.loads(run(runtime+['state',cid]));assert current['status']=='running'
probe=r'''
import hashlib,json,pathlib,subprocess,sys,sysconfig
headers=sorted(set(pathlib.Path('/usr/include').glob('**/sys/cdefs.h'))|set(pathlib.Path('/usr/local/Ascend/cann-9.2.1/tools/hcc/sysroot/usr/include').glob('**/sys/cdefs.h')))
assert headers,'repaired_image_has_no_sys_cdefs_header'
compiler='/usr/local/Ascend/cann-9.2.1/tools/hcc/bin/aarch64-target-linux-gnu-g++'
includes=list(dict.fromkeys(p for p in ['/usr/include','/usr/include/'+str(sysconfig.get_config_var('MULTIARCH') or '')] if pathlib.Path(p).is_dir()))
args=[compiler,'-std=c++20',*[v for p in includes for v in ['-isystem',p]],'-x','c++','-fsyntax-only','-']
r=subprocess.run(args,input=b'#include <format>\nint main(){auto x=std::format("{}",1);}\n',stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
report=dict(headers={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in headers},format_compile_rc=r.returncode,format_error=r.stderr.decode(errors='replace')[-1500:])
print(json.dumps(report))
'''
data=run(runtime+['exec',cid,'/usr/local/python3.12.16/bin/python3','-c',probe],70)
checked=json.loads(data)
(root/'rootfs-repair-probe.json').write_text(json.dumps(checked,indent=2)+'\n')
assert checked['format_compile_rc']==0,checked
update('repaired_rootfs_activated',rootfs=str(canonical),defective_backup=str(backup),init_pid=current['pid'],probe=checked,cleanup=cleanup)
print(json.dumps(dict(status='PASS',image_id=expected,rootfs=str(canonical),defective_backup=str(backup),probe=checked,cleanup=cleanup,npu_workloads_started=False)),flush=True)
