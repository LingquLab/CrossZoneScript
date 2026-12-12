import concurrent.futures,fcntl,hashlib,json,os,pathlib,re,shlex,shutil,stat,subprocess,sys,time
host=sys.argv[2];suffix=host.rsplit('.',1)[1]
root=pathlib.Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212');rootfs=root/'image-rootfs';work=root/'work'
image='sha256:2692371db2e06ba1d4e243ba84159384ef3802c7b23c3fadc5de610114291dda'
assert json.loads((root/'image-rootfs.json').read_text())['image_id']==image
rootinfo=work/'rootinfo'/('node'+suffix)/'clos.json'
rootinfo_hash=hashlib.sha256(rootinfo.read_bytes()).hexdigest()
if suffix=='57':
    assert rootinfo_hash=='81d7c46f34c913a9c7072f3a17321e43b31ec424dd5d71696cd4eadded30ae78','node57_rootinfo_changed'
rootinfo_key='TILEXR_UDMA_ROOTINFO_PATH'
rootinfo_env=rootinfo_key+'='+str(rootinfo)
local=pathlib.Path('/run/tilexr-pr3-green64')/('node'+suffix);local.mkdir(parents=True,exist_ok=True)
lock=(local/'prepare.lock').open('a+');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
state_root=pathlib.Path('/run/tilexr-pr3-green64/state');state_root.mkdir(parents=True,exist_ok=True)
bundle=local/'bundle';bundle.mkdir(exist_ok=True)
cid='pr3-green64-20261212-'+suffix
base=['/usr/bin/runc','--root',str(state_root)]
def run(args,timeout=30,data=None):
    r=subprocess.run(args,input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout)
    if r.returncode:raise RuntimeError('command_failed '+shlex.join(args[:5])+' '+(r.stdout+r.stderr).decode(errors='replace')[-1800:])
    return r.stdout
def ensure_dir(relative):
    path=rootfs
    for component in pathlib.PurePosixPath(relative).parts:
        path=path/component
        assert not path.is_symlink(),'mountpoint_symlink '+relative
        if not path.exists():path.mkdir()
        assert path.is_dir()
if host=='7.248.102.57':
    work.mkdir(parents=True,exist_ok=True)
    for path in [str(work).lstrip('/'),'var/log']:
        ensure_dir(path)
def occupancy():
    def card(i):
        r=subprocess.run([shutil.which('npu-smi') or '/usr/local/bin/npu-smi','info','-t','proc-mem','-i',str(i)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=12)
        text=r.stdout.decode(errors='replace')
        state='idle' if r.returncode==0 and 'No process in device.' in text else ('busy' if r.returncode==0 and re.search(r'Process id\s*:\s*\d+',text) else 'unknown')
        return dict(device=i,state=state,query_rc=r.returncode,diagnostic='' if state=='idle' else text[-220:])
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:return list(pool.map(card,range(8)))

def refresh_transport(config, status):
    """在镜像修复后，将本轮已有的空闲容器切换到URMA设备映射。"""
    linux=config['linux']
    previous=linux.get('devices', [])
    ib=[d for d in previous if d['path'].startswith('/dev/infiniband/')]
    old_env=config['process']['env']
    if not ib and rootinfo_env in old_env:
        return
    assert host=='7.248.102.57' and config['annotations']['com.codex.pr3.host']==host
    assert config['annotations']['com.codex.pr3.candidate']=='2ff3f36a450a721cce0439cbf674c31a67ec8a6d'
    assert json.loads((root/'image-rootfs.json').read_text()).get('exclusion_version')=='anchored-v2'
    assert json.loads((root/'rootfs-repair-probe.json').read_text())['format_compile_rc']==0
    build_lock=(work/'prepare-build.lock').open('a+')
    with build_lock:
        fcntl.flock(build_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        pid=status['pid']
        assert json.loads(run(base+['ps','--format','json',cid]))==[pid]
        assert (pathlib.Path('/proc')/str(pid)/'cmdline').read_bytes().split(b'\0')[:2]==[b'/bin/sleep',b'infinity']
        ids={(d['type'],d['major'],d['minor']) for d in ib}
        linux['devices']=[d for d in previous if d not in ib]
        linux['resources']['devices']=[rule for rule in linux['resources']['devices']
            if not (rule.get('allow') and (rule.get('type'),rule.get('major'),rule.get('minor')) in ids)]
        paths={d['path'] for d in linux['devices']}
        assert '/dev/ummu/tid' in paths and any(p.startswith('/dev/uburma/') for p in paths)
        config['process']['env']=[v for v in old_env if not v.startswith(rootinfo_key+'=')]+[rootinfo_env]
        spec=bundle/'config.json'
        backup=local/('before-clos-'+str(time.time_ns())+'.json')
        shutil.copyfile(spec,backup)
        staged=bundle/'config.clos.tmp'
        staged.write_text(json.dumps(config,indent=2)+'\n')
        # 该PID是已验证的本轮单一sleep；PID 1可能忽略TERM。
        for sig in ['TERM','KILL']:
            assert json.loads(run(base+['ps','--format','json',cid]))==[pid]
            run(base+['kill',cid,sig])
            for _ in range(30):
                if json.loads(run(base+['state',cid]))['status']=='stopped':break
                time.sleep(.1)
            else:continue
            break
        assert json.loads(run(base+['state',cid]))['status']=='stopped'
        run(base+['delete',cid])
        staged.replace(spec)
        with (local/'startup-clos.log').open('wb') as log:
            result=subprocess.run(base+['run','--detach','--bundle',str(bundle),'--pid-file',str(local/'init.pid'),cid],
                                  stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,timeout=60)
        assert result.returncode==0,'OCI启动失败，详见startup-clos.log；先前配置保存在'+str(backup)
before=occupancy()
existing=subprocess.run(base+['state',cid],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=20)
try:
    if existing.returncode==0:
        status=json.loads(existing.stdout)
        assert status['status']=='running' and pathlib.Path(status['bundle'])==bundle,'existing_container_requires_inspection'
        config=json.loads((bundle/'config.json').read_text())
        assert config.get('annotations',{}).get('com.codex.pr3.image')==image and config['annotations'].get('com.codex.pr3.work')==str(work)
        refresh_transport(config, status)
    else:
        config=json.loads((root/'oci-template/config.json').read_text())
        config['root']=dict(path=str(rootfs),readonly=True)
        config['hostname']='pr3-g64-'+suffix
        process=config['process'];process['terminal']=False;process['user']=dict(uid=0,gid=0);process['cwd']='/'
        process['args']=['/bin/bash','--noprofile','--norc','-c','mkdir -p /run/pr3/home /run/pr3/tmp /run/pr3/jit /run/pr3/logs; exec /bin/sleep infinity']
        env={item.split('=',1)[0]:item.split('=',1)[1] for item in json.loads((root/'image-runtime.json').read_text())['env'] if '=' in item}
        env.update(HOME='/run/pr3/home',TMPDIR='/run/pr3/tmp',TMP='/run/pr3/tmp',TEMP='/run/pr3/tmp',XDG_CACHE_HOME='/run/pr3/home/.cache',PYTHONDONTWRITEBYTECODE='1',DG_JIT_CACHE_DIR='/run/pr3/jit')
        env[rootinfo_key]=str(rootinfo)
        process['env']=[key+'='+value for key,value in env.items()]
        caps=['CAP_AUDIT_WRITE','CAP_CHOWN','CAP_DAC_OVERRIDE','CAP_FOWNER','CAP_FSETID','CAP_KILL','CAP_MKNOD','CAP_NET_BIND_SERVICE','CAP_NET_RAW','CAP_SETFCAP','CAP_SETGID','CAP_SETPCAP','CAP_SETUID','CAP_SYS_CHROOT']
        process['capabilities']=dict(bounding=caps,effective=caps,permitted=caps,inheritable=[],ambient=[])
        process['rlimits']=[dict(type='RLIMIT_NOFILE',hard=65536,soft=65536)]
        linux=config['linux'];linux['namespaces']=[n for n in linux['namespaces'] if n['type']!='network'];linux['cgroupsPath']='/tilexr-pr3-green64/'+cid
        mounts=[x for x in config.get('mounts',[]) if x['destination'] not in ['/run','/var/log','/root/ascend','/dev/shm']]
        mounts+=[dict(destination='/run',type='tmpfs',source='tmpfs',options=['nosuid','nodev','mode=755','size=8g']),dict(destination='/var/log',type='tmpfs',source='tmpfs',options=['nosuid','nodev','mode=755','size=512m']),dict(destination='/root/ascend',type='tmpfs',source='tmpfs',options=['nosuid','nodev','mode=755','size=512m']),dict(destination='/dev/shm',type='tmpfs',source='shm',options=['nosuid','noexec','nodev','mode=1777','size=16g'])]
        mounts.append(dict(destination=str(work),type='bind',source=str(work),options=['rbind','rw' if host=='7.248.102.57' else 'ro']))
        for path in ['/usr/local/Ascend/driver','/etc/ascend_install.info','/etc/hccn.conf']:
            assert pathlib.Path(path).exists(),path
            mounts.append(dict(destination=path,type='bind',source=path,options=['rbind','ro']))
        nodes=[pathlib.Path('/dev/davinci'+str(i)) for i in range(8)]+[pathlib.Path('/dev/davinci_manager')]
        nodes += [pathlib.Path(p) for p in ['/dev/hisi_hdc','/dev/devmm_svm'] if pathlib.Path(p).is_char_device()]
        for directory in ['/dev/uburma','/dev/ummu']:
            nodes += [p for p in pathlib.Path(directory).glob('*') if p.is_char_device()]
        devices=linux.setdefault('devices',[]);rules=linux.setdefault('resources',{}).setdefault('devices',[])
        for path in sorted(set(nodes)):
            st=path.stat();assert stat.S_ISCHR(st.st_mode),str(path)
            major,minor=os.major(st.st_rdev),os.minor(st.st_rdev)
            devices.append(dict(path=str(path),type='c',major=major,minor=minor,fileMode=stat.S_IMODE(st.st_mode),uid=0,gid=0))
            rules.append(dict(allow=True,type='c',major=major,minor=minor,access='rwm'))
        config['mounts']=mounts;config['annotations']={'com.codex.pr3.image':image,'com.codex.pr3.candidate':'2ff3f36a450a721cce0439cbf674c31a67ec8a6d','com.codex.pr3.host':host,'com.codex.pr3.work':str(work)}
        (bundle/'config.json').write_text(json.dumps(config,indent=2)+'\n')
        with (local/'startup.log').open('wb') as log:
            r=subprocess.run(base+['run','--detach','--bundle',str(bundle),'--pid-file',str(local/'init.pid'),cid],stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,timeout=60)
        if r.returncode:raise RuntimeError('oci_start_failed '+(local/'startup.log').read_text(errors='replace')[-1800:])
    status=json.loads(run(base+['state',cid]))
    assert status['status']=='running'
    transport_probe = """import hashlib,json,os
from pathlib import Path
info = Path(os.environ['TILEXR_UDMA_ROOTINFO_PATH'])
ub = sorted(str(p) for p in Path('/dev/uburma').glob('*') if p.is_char_device())
ummu = Path('/dev/ummu/tid').is_char_device()
ib = sorted(str(p) for p in Path('/dev/infiniband').glob('*') if p.is_char_device())
assert ub and ummu and not ib, dict(uburma_count=len(ub), ummu=ummu, ib_nodes=ib)
print(json.dumps(dict(uburma_count=len(ub), ummu=ummu, ib_nodes=ib, rootinfo=str(info), rootinfo_sha256=hashlib.sha256(info.read_bytes()).hexdigest())))"""
    transport = json.loads(run(base+['exec',cid,'/usr/local/python3.12.16/bin/python3','-c',transport_probe]))
    assert transport['rootinfo']==str(rootinfo) and transport['rootinfo_sha256']==rootinfo_hash
    probe="import ctypes,importlib.metadata as metadata,importlib.util,json,os,pathlib,shutil,sys\nimport torch,torch_npu\ncount=torch.npu.device_count()\nresult=dict(python=sys.version.split()[0],torch=torch.__version__,torch_npu=getattr(torch_npu,'__version__','unknown'),npu_count=count,selected_toolkit=os.environ.get('ASCEND_HOME_PATH'),tool_paths={x:shutil.which(x) for x in ['git','cmake','ninja','g++','make','curl','wget']},headers=dict(elfutils=pathlib.Path('/usr/include/elfutils/libdwfl.h').is_file()),packages={})\nfor name in ['numpy','pybind11','setuptools','wheel','tilelang']:\n    try:result['packages'][name]=metadata.version(name)\n    except metadata.PackageNotFoundError:result['packages'][name]=None\nresult['toolkit_roots']=[p.name for p in pathlib.Path('/usr/local/Ascend').iterdir() if p.is_dir()]\nresult['driver_libraries']=sorted({line.split()[-1] for line in pathlib.Path('/proc/self/maps').read_text().splitlines() if '/libascend_hal.so' in line})\nassert count==8,result\nassert result['driver_libraries'] and all('/usr/local/Ascend/driver/' in p and '/devlib/' not in p for p in result['driver_libraries']),result\n\nprint(json.dumps(result))\n"
    setup='set -e; source /usr/local/Ascend/cann-9.2.1/set_env.sh; export TORCH_DEVICE_BACKEND_AUTOLOAD=1 OMP_NUM_THREADS=1; export PYTHONPATH="/usr/local/python3.12.16/lib/python3.12/site-packages${PYTHONPATH:+:$PYTHONPATH}"; export LD_LIBRARY_PATH="/usr/local/python3.12.16/lib/python3.12/site-packages/torch_npu/lib:/usr/local/python3.12.16/lib/python3.12/site-packages/torch/lib:/usr/local/Ascend/cann-9.2.1/lib64:/usr/local/Ascend/cann-9.2.1/lib64/plugin/opskernel:/usr/local/Ascend/cann-9.2.1/lib64/plugin/nnengine:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64:/usr/local/python3.12.16/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"; exec /usr/local/python3.12.16/bin/python3 -'
    metadata=json.loads(run(base+['exec',cid,'/bin/bash','--noprofile','--norc','-c',setup],100,probe.encode()))
    result=dict(host=host,container=cid,status=status['status'],init_pid=status['pid'],state_root=str(state_root),bundle=str(bundle),rootfs=str(rootfs),shared_write=host=='7.248.102.57',metadata=metadata,preflight=before,postflight=occupancy(),npu_workloads_started=False)
    result['transport_devices'] = transport
    (local/'readiness.json').write_text(json.dumps(result,indent=2)+'\n')
    if host=='7.248.102.57':(root/'leader-container-readiness.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result),flush=True)
except BaseException as error:
    failure=dict(host=host,container=cid,error_type=type(error).__name__,error=str(error)[-2200:],npu_workloads_started=False)
    (local/'readiness-failure.json').write_text(json.dumps(failure,indent=2)+'\n')
    print(json.dumps(failure),flush=True)
    raise
