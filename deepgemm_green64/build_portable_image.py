"""在57将已验证的编译环境封装为Docker镜像，原子发布到共享盘。"""
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import time
import uuid

ROOT = Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212')
WORK = ROOT/'work'
TAG = 'deepep-pr3:green64-2ff3f36-cann921-20261212'
BASE = 'sha256:2692371db2e06ba1d4e243ba84159384ef3802c7b23c3fadc5de610114291dda'
OUTPUT = ROOT/'images'
FINAL = OUTPUT/'deepep-pr3-green64-2ff3f36-cann921-20261212.tar'
PARSER = {'tree_sitter-0.27.0-': '61a7637786ca2efead67e9861746a2876b3e5ef5fa2542ed278f4dbe5976bfa7',
          'tree_sitter_cpp-0.23.4-': 'ccc43ddf1279d5d5a4ef190373f4cb16522801bec4492bcd4754edf2aeba2b7b'}

def checkpoint(stage):
    p=OUTPUT/'portable-stage.json'
    temporary=p.with_suffix('.tmp')
    temporary.write_text(json.dumps(dict(stage=stage,updated=time.time()))+'\n')
    temporary.replace(p)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for data in iter(lambda: stream.read(8*1024**2), b''):
            h.update(data)
    return h.hexdigest()


def context(dest, result):
    runtime=['runc','--root','/run/tilexr-pr3-green64/state','exec','pr3-green64-20261212-57']
    wheel=Path(result['wheel'])
    assert wheel.parent==WORK/'wheels' and digest(wheel)==result['wheel_sha256']=='fad434dba10a051f577750c9e88d34309c1b44c1ed4aedce0bcce6bc05f8819f'
    sdk=WORK/'TileXR/install'
    assert digest(sdk/'lib64/libtile-comm.so')==result['sdk_library_sha256']=='7b00ff01f464d7eb3844e6f1ef14eb36aa3e7dc0da819bd303b838ce1f22c259'
    with tarfile.open(dest/'payload.tar','w') as tar:
        for rel,commit in [('DeepGEMM-Ascend',result['candidate']),('TileXR/source',result['sdk_commit'])]:
            prefix=WORK/rel
            git=runtime+['git','-C',str(prefix)]
            assert subprocess.check_output(git+['rev-parse','HEAD'],timeout=45).decode().strip()==commit
            files=subprocess.check_output(git+['ls-files','-z','--recurse-submodules'],timeout=120).split(b'\0')
            for item in filter(None,files):
                entry=Path(os.fsdecode(item))
                assert not entry.is_absolute() and not {'.git','..'}.intersection(entry.parts)
                tar.add(prefix/entry,arcname=str(Path(rel)/entry),recursive=False)
        tar.add(sdk,arcname='TileXR/install')
        tar.add(wheel,arcname='wheels/'+wheel.name)
        for prefix,sha in PARSER.items():
            pkg,=(WORK/'incoming').glob(prefix+'*.whl')
            assert digest(pkg)==sha
            tar.add(pkg,arcname='wheels/'+pkg.name)
        env=(WORK/'runtime.env.sh').read_text().replace(str(WORK),'/opt/pr3')
        doc=json.dumps({key:result[key] for key in ('candidate','sdk_commit','wheel_sha256','sdk_library_sha256','parser_versions','compatibility_patches')},indent=2)
        for name,value in [('runtime.env.sh',env),('build.json',doc)]:
            data=value.encode(); info=tarfile.TarInfo(name);info.size=len(data);info.mode=0o644
            tar.addfile(info,io.BytesIO(data))
    (dest/'Dockerfile').write_text('''FROM deepep_test:zzy
USER root
WORKDIR /opt/pr3
ADD payload.tar /opt/pr3/
RUN /usr/local/python3.12.16/bin/python3 -m venv --system-site-packages /opt/pr3/venv && /opt/pr3/venv/bin/python3 -m pip --disable-pip-version-check install --ignore-installed --no-index --no-deps /opt/pr3/wheels/*.whl
ENV VIRTUAL_ENV=/opt/pr3/venv
ENV PATH=/opt/pr3/venv/bin:${PATH}
LABEL org.opencontainers.image.revision="2ff3f36a450a721cce0439cbf674c31a67ec8a6d"
''')


def main():
    OUTPUT.mkdir(exist_ok=True)
    with (OUTPUT/'build-portable.lock').open('a+') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        marker=FINAL.with_suffix('.json')
        if FINAL.exists():
            report=json.loads(marker.read_text())
            assert report['tag']==TAG and digest(FINAL)==report['archive_sha256']
            print(json.dumps(report));return
        source=Path('/share/c00996840/deepep_test_zzy.tar')
        assert source.stat().st_size==36816489472
        result=json.loads((WORK/'wheel-build-result.json').read_text())
        assert result['candidate']=='2ff3f36a450a721cce0439cbf674c31a67ec8a6d'
        assert result['sdk_commit']=='365cb557d05ffa9d94e5d04b41596d08a3df0385'
        assert shutil.disk_usage('/dev/shm').free>source.stat().st_size*3+16*1024**3
        assert shutil.disk_usage(OUTPUT).free>source.stat().st_size*2
        with tempfile.TemporaryDirectory(dir=OUTPUT,prefix='.pr3-context-') as tmp:
            checkpoint('preparing_context')
            folder=Path(tmp);context(folder,result)
            ram=Path(tempfile.mkdtemp(dir='/dev/shm',prefix='pr3-portable-'))
            (ram/'config.json').write_text('{}')
            sock='unix://'+str(ram/'socket')
            docker=['docker','--host',sock]
            def cli(args, timeout):
                return subprocess.check_output(docker+args,timeout=timeout,stderr=log,
                    env=dict(os.environ,DOCKER_BUILDKIT='0')).decode().strip()
            argv=['dockerd','--config-file',str(ram/'config.json'),'--data-root',str(ram/'data'),
                  '--exec-root',str(ram/'exec'),'--pidfile',str(ram/'daemon.pid'),'--host',sock,
                  '--bridge','none','--iptables=false','--ip6tables=false','--ip-forward=false',
                  '--ip-masq=false','--userland-proxy=false','--storage-driver','overlay2',
                  '--containerd-namespace','pr3-portable','--containerd-plugins-namespace','pr3-portable-plugins']
            with (OUTPUT/'portable-build.log').open('ab') as log:
                daemon=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
                try:
                    for _ in range(60):
                        if daemon.poll() is not None:raise RuntimeError('private daemon exited')
                        try:cli(['info','--format','{{.Driver}}'],4);break
                        except (subprocess.CalledProcessError,subprocess.TimeoutExpired):time.sleep(1)
                    else:raise RuntimeError('private daemon unavailable')
                    checkpoint('loading_base_image')
                    cli(['load','-i',str(source)],1800)
                    assert cli(['image','inspect','--format','{{.Id}}','deepep_test:zzy'],30)==BASE
                    checkpoint('building_compiled_image')
                    subprocess.run(docker+['build','--network=none','--pull=false','-t',TAG,str(folder)],
                                   stdout=log,stderr=log,check=True,timeout=1200,env=dict(os.environ,DOCKER_BUILDKIT='0'))
                    image_id=cli(['image','inspect','--format','{{.Id}}',TAG],30)
                    size=int(cli(['image','inspect','--format','{{.Size}}',TAG],30))
                    # 无设备、无挂载，从新镜像独立验证。
                    probe="""import glob,hashlib,importlib.metadata as m,json,pathlib,sys
root=pathlib.Path('/opt/pr3')
b=json.loads((root/'build.json').read_text())
for k,v in b['parser_versions'].items():assert m.version(k)==v
pkg=m.distribution('deep_gemm')
assert pathlib.Path(pkg.locate_file('deep_gemm/_C.pyi')).is_relative_to(root/'venv')
assert (root/'DeepGEMM-Ascend/tests/megamoe_tilexr.py').is_file()
assert (root/'TileXR/source/src/comm').is_dir()
for key,path in [('wheel_sha256',next((root/'wheels').glob('deep_gemm-*.whl'))),('sdk_library_sha256',root/'TileXR/install/lib64/libtile-comm.so')]:
    assert hashlib.sha256(path.read_bytes()).hexdigest()==b[key]
print('verified')
"""
                    assert cli(['run','--rm','--network=none','--entrypoint','/opt/pr3/venv/bin/python3',TAG,'-c',probe],120)=='verified'
                    checkpoint('saving_compiled_image')
                    saved=folder/'image.tar'
                    cli(['save','-o',str(saved),TAG],1800)
                    checkpoint('exporting_shared_image_rootfs')
                    rootfs=OUTPUT/'rootfs'
                    assert not rootfs.exists(),'existing_shared_image_rootfs_requires_inspection'
                    stage=OUTPUT/('.rootfs-'+uuid.uuid4().hex[:10])
                    stage.mkdir()
                    metadata=json.loads(cli(['image','inspect',TAG],30))[0]
                    create=['create','--name','pr3-portable-export','--entrypoint','/bin/true']
                    for i,destination in enumerate((metadata['Config'].get('Volumes') or {}).keys()):
                        empty=ram/('volume-'+str(i));empty.mkdir()
                        create+=['--mount','type=bind,src='+str(empty)+',dst='+destination]
                    cli(create+[image_id],60)
                    flags=['--anchored',*[f'--exclude={prefix}{name}/*' for name in ('dev','proc','sys') for prefix in ('','./')]]
                    sender=subprocess.Popen(docker+['export','pr3-portable-export'],stdout=subprocess.PIPE,stderr=log)
                    receiver=subprocess.Popen(['tar','--no-same-owner',*flags,'-xpf','-','-C',str(stage)],
                                              stdin=sender.stdout,stdout=log,stderr=log)
                    sender.stdout.close()
                    try:
                        assert receiver.wait(timeout=1500)==0 and sender.wait(timeout=60)==0,'image_rootfs_export_failed'
                    finally:
                        for process in (receiver,sender):
                            if process.poll() is None:
                                process.terminate()
                                try:process.wait(timeout=10)
                                except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
                    cli(['rm','pr3-portable-export'],30)
                    for rel in ('run','tmp','var/log','root/ascend','usr/local/Ascend/driver'):
                        current=stage
                        for part in Path(rel).parts:
                            current=current/part
                            assert not current.is_symlink(),'runtime_mountpoint_symlink'
                            current.mkdir(exist_ok=True)
                    for rel in ('etc/hccn.conf','etc/ascend_install.info'):
                        if not (stage/rel).exists():(stage/rel).touch()
                    assert (stage/'usr/include/sys/cdefs.h').is_file()
                    assert (stage/'opt/pr3/build.json').is_file()
                    stage.rename(rootfs)
                    runtime_file=OUTPUT/'image-runtime.json'
                    runtime_file.write_text(json.dumps(dict(image_id=image_id,env=metadata['Config']['Env']))+'\n')
                    report=dict(tag=TAG,image_id=image_id,image_size=size,base=BASE,archive=str(FINAL),archive_bytes=saved.stat().st_size,
                                archive_sha256=digest(saved),rootfs=str(rootfs),image_runtime=str(runtime_file),
                                wheel_sha256=result['wheel_sha256'],npu_workloads_started=False)
                finally:
                    if daemon.poll() is None:
                        daemon.terminate();daemon.wait(timeout=90)
                    if any(str(ram) in line for line in Path('/proc/self/mountinfo').read_text().splitlines()):
                        raise RuntimeError('private mounts still present; RAM directory preserved')
                    if str(ram) in subprocess.check_output(['ps','-eo','args=']).decode(errors='replace'):
                        raise RuntimeError('private processes still present; RAM directory preserved')
                    assert ram.parent==Path('/dev/shm') and ram.name.startswith('pr3-portable-')
                    shutil.rmtree(ram)
                pending=folder/'result.json';pending.write_text(json.dumps(report,indent=2)+'\n')
                saved.rename(FINAL);pending.replace(marker)
                checkpoint('completed')
                print(json.dumps(report))


if __name__=='__main__':
    main()
