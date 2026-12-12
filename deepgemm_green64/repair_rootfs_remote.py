# 仅互斥本轮CPU构建；不触碰nightly和其他容器。
import fcntl,hashlib,json,os,pathlib,shlex,shutil,signal,stat,subprocess,sys,tarfile,tempfile,time,uuid
root=pathlib.Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212');root.mkdir(parents=True,exist_ok=True)
lock=(root/'image-package.lock').open('a+');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
build_lock=(root/'work/prepare-build.lock').open('a+');fcntl.flock(build_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
archive=pathlib.Path('/share/c00996840/deepep_test_zzy.tar');rootfs=root/'image-rootfs.anchored-v2';marker=root/'image-rootfs.anchored-v2.json'
expected='sha256:2692371db2e06ba1d4e243ba84159384ef3802c7b23c3fadc5de610114291dda';tag='deepep_test:zzy'
checkpoint=root/'image-package-anchored-v2-state.json';daemon=None;ram=None;daemon_log=None;cleanup={}
state=dict(image_id=expected,image_tag=tag,archive=str(archive),rootfs=str(rootfs),candidate='2ff3f36a450a721cce0439cbf674c31a67ec8a6d',npu_workloads_started=False)
def update(stage,**fields):
    state.update(stage=stage,updated=time.time(),**fields)
    p=checkpoint.with_suffix('.tmp');p.write_text(json.dumps(state,indent=2)+'\n');p.replace(checkpoint)
    print(json.dumps(dict(stage=stage,**fields)),flush=True)
def run(args,timeout=30,cwd=None):
    r=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,cwd=cwd)
    if r.returncode:raise RuntimeError('command_failed '+shlex.join(args[:4])+' '+(r.stdout+r.stderr).decode(errors='replace')[-1500:])
    return r.stdout
def stop_owned_daemon():
    global daemon
    if daemon is not None and daemon.poll() is None:
        daemon.terminate()
        try:daemon.wait(timeout=45)
        except subprocess.TimeoutExpired:os.killpg(daemon.pid,signal.SIGKILL);daemon.wait(timeout=5)
    if daemon_log is not None:daemon_log.close()
    if ram is not None:
        path=str(ram)
        active_mounts=[x for x in pathlib.Path('/proc/self/mountinfo').read_text().splitlines() if path in x]
        ps=subprocess.check_output(['ps','-eo','pid,args'],timeout=10).decode(errors='replace')
        active=[x[:250] for x in ps.splitlines() if path in x]
        cleanup.update(daemon_exited=daemon is None or daemon.poll() is not None,remaining_mounts=len(active_mounts),remaining_processes=active)
        if not active_mounts and not active:
            assert ram.resolve().parent==pathlib.Path('/dev/shm').resolve() and ram.name.startswith('pr3-g64-image-')
            removed=subprocess.run(['rm','-rf','--',str(ram)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=180)
            cleanup['ram_removed']=removed.returncode==0 and not ram.exists()
        else:cleanup['ram_removed']=False
try:
    st=archive.stat()
    assert st.st_size==36816489472,'archive_size_changed'
    with tarfile.open(archive,'r:') as saved:
        item=next(x for x in json.load(saved.extractfile('manifest.json')) if tag in x.get('RepoTags',[]))
        raw=saved.extractfile(item['Config']).read();assert 'sha256:'+hashlib.sha256(raw).hexdigest()==expected,'archive_config_changed'
        image_config=json.loads(raw)
    if st.st_mtime_ns==1797047588664175818:
        sha='bc0603ce33f2f75795442a0c6657a380a769dfbab7f7636c02f958833879d13e'
        hash_source='previous_complete_hash_same_size_and_mtime'
    else:
        update('hashing_archive')
        h=hashlib.sha256()
        with archive.open('rb') as stream:
            for block in iter(lambda:stream.read(16*1024**2),b''):h.update(block)
        sha=h.hexdigest();hash_source='current_full_hash'
    state.update(archive_sha256=sha,archive_hash_source=hash_source)
    if rootfs.exists():
        assert marker.is_file() and json.loads(marker.read_text())['image_id']==expected and json.loads(marker.read_text()).get('exclusion_version')=='anchored-v2','existing_rootfs_not_verified'
        update('reuse_verified_rootfs')
    else:
        budget=archive.stat().st_size*3+8*1024**3
        assert shutil.disk_usage('/dev/shm').free>budget,'insufficient_ram_disk'
        available=int(next(x.split()[1] for x in pathlib.Path('/proc/meminfo').read_text().splitlines() if x.startswith('MemAvailable:')))*1024
        assert available>budget,'insufficient_available_memory'
        ram=pathlib.Path(tempfile.mkdtemp(prefix='pr3-g64-image-',dir='/dev/shm'))
        (ram/'daemon.json').write_text('{}\n')
        sock='unix://'+str(ram/'docker.sock')
        docker=['docker','--host',sock]
        argv=['dockerd','--config-file',str(ram/'daemon.json'),'--data-root',str(ram/'data'),'--exec-root',str(ram/'exec'),'--pidfile',str(ram/'daemon.pid'),'--host',sock,'--storage-driver','overlay2','--bridge','none','--iptables=false','--ip6tables=false','--ip-forward=false','--ip-masq=false','--userland-proxy=false','--containerd-namespace','pr3-green64-image','--containerd-plugins-namespace','pr3-green64-image-plugins']
        daemon_log=(root/'private-image-daemon.log').open('wb')
        daemon=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=daemon_log,stderr=subprocess.STDOUT,start_new_session=True)
        update('starting_private_ram_daemon',ram_root=str(ram),daemon_pid=daemon.pid)
        ready=False;started=time.monotonic()
        while time.monotonic()-started<90:
            if daemon.poll() is not None:break
            p=subprocess.run(docker+['info','--format','{{.Driver}}'],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=4)
            if p.returncode==0:ready=True;break
            time.sleep(1)
        if not ready:raise RuntimeError('private_daemon_start_failed '+(root/'private-image-daemon.log').read_text(errors='replace')[-1800:])
        update('loading_image_in_ram',storage_driver=p.stdout.decode().strip())
        with (root/'docker-load-ram.log').open('wb') as log:
            loaded=subprocess.run(docker+['image','load','--input',str(archive)],stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,timeout=1200)
        if loaded.returncode:raise RuntimeError('ram_image_load_failed '+(root/'docker-load-ram.log').read_text(errors='replace')[-1800:])
        info=json.loads(run(docker+['image','inspect',tag]))[0];assert info['Id']==expected
        exporter='pr3-rootfs-export'
        argv=docker+['create','--name',exporter,'--entrypoint','/bin/true']
        for i,destination in enumerate((image_config.get('config',{}).get('Volumes') or {}).keys()):
            empty=ram/('volume-'+str(i));empty.mkdir();argv+=['--mount','type=bind,src='+str(empty)+',dst='+destination]
        run(argv+[tag],60)
        staging=root/('.rootfs.prepare-'+uuid.uuid4().hex[:8]);staging.mkdir()
        update('exporting_shared_rootfs',staging=str(staging))
        ownership=root/('.ownership-probe-'+uuid.uuid4().hex[:8]);ownership.touch()
        preserve_owner=True
        try:os.chown(ownership,1000,1000)
        except PermissionError:preserve_owner=False
        finally:ownership.unlink()
        tar_args=['tar','--numeric-owner','--same-owner' if preserve_owner else '--no-same-owner','--anchored','--exclude=dev/*','--exclude=./dev/*','--exclude=proc/*','--exclude=./proc/*','--exclude=sys/*','--exclude=./sys/*','-xpf','-','-C',str(staging)]
        with (root/'docker-export-ram.log').open('wb') as elog,(root/'rootfs-extract-ram.log').open('wb') as tlog:
            sender=subprocess.Popen(docker+['export',exporter],stdout=subprocess.PIPE,stderr=elog,start_new_session=True)
            receiver=subprocess.Popen(tar_args,stdin=sender.stdout,stdout=tlog,stderr=subprocess.STDOUT,start_new_session=True);sender.stdout.close()
            try:
                trc=receiver.wait(timeout=1200);erc=sender.wait(timeout=45)
                if trc or erc:raise RuntimeError('rootfs_export_failed '+json.dumps(dict(tar_rc=trc,export_rc=erc))+' '+(root/'rootfs-extract-ram.log').read_text(errors='replace')[-1700:])
            finally:
                for process in (receiver,sender):
                    if process.poll() is None:
                        os.killpg(process.pid,signal.SIGTERM)
                        try:process.wait(timeout=5)
                        except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=3)
        staging.rename(rootfs)
        marker.write_text(json.dumps(dict(image_id=expected,image_tag=tag,archive_sha256=sha,rootfs=str(rootfs),preserved_ownership=preserve_owner,virtual_filesystems_supplied_by_runtime=True,exclusion_version='anchored-v2'),indent=2)+'\n')
        run(docker+['rm',exporter],30)
        stop_owned_daemon()
        assert cleanup.get('ram_removed'),'private_daemon_cleanup_incomplete'
    for name in ['share','run','dev','proc','sys','tmp','root/ascend','usr/local/Ascend/driver']:
        current=rootfs
        for part in pathlib.PurePosixPath(name).parts:
            current=current/part
            assert not current.is_symlink(),'mountpoint_parent_is_symlink '+name
            if not current.exists():current.mkdir()
            assert current.is_dir(),'mountpoint_not_directory '+name
    for name in ['etc/ascend_install.info','etc/hccn.conf','etc/tilexr-rootinfo.json']:
        p=rootfs/name
        if not p.exists() and not p.is_symlink():p.touch()
    template=root/'oci-template';template.mkdir(exist_ok=True)
    if not (template/'config.json').exists():run(['/usr/bin/runc','spec'],30,cwd=template)
    env=image_config.get('config',{}).get('Env') or []
    (root/'image-runtime.anchored-v2.json').write_text(json.dumps(dict(image_id=expected,env=env,working_dir=image_config.get('config',{}).get('WorkingDir','/'),rootfs=str(rootfs)),indent=2)+'\n')
    result=dict(image_id=expected,image_tag=tag,archive_sha256=sha,rootfs=str(rootfs),oci_template=str(template/'config.json'),environment_entries=len(env),cleanup=cleanup,npu_workloads_started=False)
    update('shared_rootfs_ready',result=result)
    print(json.dumps(result),flush=True)
except BaseException as error:
    try:stop_owned_daemon()
    except BaseException as cleanup_error:cleanup['error']=str(cleanup_error)[-700:]
    update('failed',error_type=type(error).__name__,error=str(error)[-2000:],cleanup=cleanup)
    raise
