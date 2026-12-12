"""磁盘不足时以共享镜像根文件系统启动当前节点的OCI容器。"""
import stat

rootfs=Path(REPORT['rootfs'])
runtime_info=json.loads(Path(REPORT['image_runtime']).read_text())
assert runtime_info['image_id']==image
assert rootfs.is_dir() and not rootfs.is_symlink()
state_dir=Path('/run/pr3-portable-state')
state_dir.mkdir(exist_ok=True)
runtime=['/usr/bin/runc','--root',str(state_dir)]
bundle=local/'bundle'
bundle.mkdir(exist_ok=True)
state_query=subprocess.run(runtime+['state',node],capture_output=True,text=True,timeout=20)
if state_query.returncode==0:
    state=json.loads(state_query.stdout)
    assert state['status']=='running' and Path(state['bundle'])==bundle
    config=json.loads((bundle/'config.json').read_text())
    assert config.get('annotations',{}).get('pr3.image')==image
    assert config['annotations'].get('pr3.host')==HOST
else:
    subprocess.run(['/usr/bin/runc','spec'],cwd=bundle,check=True,timeout=20,capture_output=True)
    config=json.loads((bundle/'config.json').read_text())
    config['root']=dict(path=str(rootfs),readonly=True)
    config['hostname']='pr3-'+HOST.rsplit('.',1)[1]
    process=config['process']
    process.update(terminal=False,user=dict(uid=0,gid=0),cwd='/opt/pr3',args=['/bin/sleep','infinity'])
    env=dict(item.split('=',1) for item in runtime_info['env'] if '=' in item)
    env.update(HOME='/run/pr3-out/home',TMPDIR='/tmp',PYTHONDONTWRITEBYTECODE='1',
               TILEXR_UDMA_ROOTINFO_PATH='/run/pr3-topology/clos.json',DG_JIT_CACHE_DIR='/run/pr3-out/jit')
    process['env']=[k+'='+v for k,v in env.items()]
    process['rlimits']=[dict(type='RLIMIT_NOFILE',hard=65536,soft=65536)]
    process['capabilities']=dict(bounding=['CAP_AUDIT_WRITE','CAP_CHOWN','CAP_DAC_OVERRIDE',
        'CAP_FOWNER','CAP_FSETID','CAP_KILL','CAP_MKNOD','CAP_NET_BIND_SERVICE','CAP_NET_RAW',
        'CAP_SETFCAP','CAP_SETGID','CAP_SETPCAP','CAP_SETUID','CAP_SYS_CHROOT'])
    for field in ('effective','permitted'):
        process['capabilities'][field]=list(process['capabilities']['bounding'])
    process['capabilities'].update(inheritable=[],ambient=[])
    linux=config['linux']
    linux['namespaces']=[n for n in linux['namespaces'] if n['type']!='network']
    linux['cgroupsPath']='/pr3-portable/'+node
    mounts=[m for m in config['mounts'] if m['destination'] not in ('/run','/tmp','/var/log','/root/ascend','/dev/shm')]
    for destination,size,mount_mode in [('/run','8g','755'),('/tmp','8g','1777'),('/var/log','512m','755'),
                                  ('/root/ascend','512m','755'),('/dev/shm','16g','1777')]:
        mounts.append(dict(destination=destination,type='tmpfs',source='tmpfs',
                           options=['nosuid','nodev','mode='+mount_mode,'size='+size]))
    mounts+= [
        dict(destination='/run/pr3-out',type='bind',source=str(output),options=['rbind','rw']),
        dict(destination='/run/pr3-topology',type='bind',source=str(topology),options=['rbind','ro'])]
    for path in ('/usr/local/Ascend/driver','/etc/ascend_install.info','/etc/hccn.conf'):
        mounts.append(dict(destination=path,type='bind',source=path,options=['rbind','ro']))
    for path in devices:
        info=path.stat()
        assert stat.S_ISCHR(info.st_mode)
        major,minor=os.major(info.st_rdev),os.minor(info.st_rdev)
        linux.setdefault('devices',[]).append(dict(path=str(path),type='c',major=major,minor=minor,
                                                   fileMode=stat.S_IMODE(info.st_mode),uid=0,gid=0))
        linux.setdefault('resources',{}).setdefault('devices',[]).append(
            dict(allow=True,type='c',major=major,minor=minor,access='rwm'))
    config['mounts']=mounts
    config['annotations']={'pr3.image':image,'pr3.host':HOST,'pr3.deployment':node}
    (bundle/'config.json').write_text(json.dumps(config,indent=2)+'\n')
    with (local/'runc-start.log').open('wb') as log:
        result=subprocess.run(runtime+['run','--detach','--bundle',str(bundle),'--pid-file',
                             str(local/'init.pid'),node],stdin=subprocess.DEVNULL,stdout=log,stderr=log,timeout=60)
    if result.returncode:
        raise RuntimeError('runc startup failed: '+(local/'runc-start.log').read_text(errors='replace')[-1000:])
    state=json.loads(subprocess.check_output(runtime+['state',node],timeout=20))
    assert state['status']=='running'


def container_exec(*args):
    p=subprocess.run(runtime+['exec',node,*args],capture_output=True,text=True,timeout=90)
    if p.returncode:
        raise RuntimeError('container probe failed: '+p.stderr[-1000:])
    return p.stdout.strip()
