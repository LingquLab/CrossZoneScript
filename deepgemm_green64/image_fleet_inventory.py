"""核对打包输入和八台目标机的共享盘、镜像层及容量，使用绿区 OpenSSH 已配置的认证。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import shlex
import subprocess

SOURCE = ('7.248.102.57', 22)
TARGETS = [('7.248.102.' + str(suffix), 2222 if suffix == 53 else 22)
           for suffix in (53, 54, 55, 56, 65, 66, 67, 68)]
JUMP = 'root@7.221.134.132'
TAG = 'deepep-pr3:green64-2ff3f36-cann921-20261212'

PROBE = r'''
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile

root = Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212')
work = root/'work'
archive = Path('/share/c00996840/deepep_test_zzy.tar')
expected_image = 'sha256:2692371db2e06ba1d4e243ba84159384ef3802c7b23c3fadc5de610114291dda'
candidate = '2ff3f36a450a721cce0439cbf674c31a67ec8a6d'

def cli(argv):
    result = subprocess.run(argv, capture_output=True, timeout=30)
    return result.returncode, result.stdout.decode(errors='replace').strip()

def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(4*1024*1024), b''):
            value.update(block)
    return value.hexdigest()

def disk(path):
    fs = os.statvfs(path)
    return dict(free=fs.f_bavail*fs.f_frsize, free_inodes=fs.f_favail, readonly=bool(fs.f_flag & os.ST_RDONLY))

def inspect_image(tag):
    rc, output = cli(['docker','image','inspect',tag,'--format','{{json .RootFS.Layers}} {{.Id}} {{.Size}}'])
    if rc:
        return None
    layers, img, size = output.rsplit(' ',2)
    return dict(id=img, layers=json.loads(layers), size=int(size))

host, tag, mode = sys.argv[1:]
rc, docker_root = cli(['docker','info','--format','{{.DockerRootDir}}']) if shutil.which('docker') else (1,'')
docker_ok = rc == 0 and Path(docker_root).is_dir()
manifest = json.loads((work/'wheel-build-result.json').read_text()) if (work/'wheel-build-result.json').is_file() else {}
result = dict(host=host, hostname=platform.node(), arch=platform.machine(), docker_ok=docker_ok,
              docker_storage=disk(docker_root) if docker_ok else None, runc=shutil.which('runc'),
              shared=disk(root) if root.is_dir() else None, ram=disk('/dev/shm'),
              archive_bytes=archive.stat().st_size if archive.is_file() else None,
              shared_build=(manifest.get('candidate')==candidate), npu_workloads_started=False)
if docker_ok:
    result['base_image']=inspect_image(expected_image)
    result['tag_before']=inspect_image(tag)
    # 仅返回各本地镜像的层摘要，用于估算增量；不带其他项目名称或环境信息。
    rc, ids=cli(['docker','image','ls','-q','--no-trunc'])
    if rc == 0:
        image_ids=list(dict.fromkeys(ids.splitlines()))
        stored=set()
        for offset in range(0,len(image_ids),40):
            rc,layers=cli(['docker','image','inspect','--format','{{json .RootFS.Layers}}',*image_ids[offset:offset+40]])
            if rc==0:
                for line in layers.splitlines():
                    stored.update(json.loads(line) or [])
        result['stored_layers']=sorted(stored)
if mode=='source':
    assert manifest.get('candidate') == candidate and manifest.get('sdk_commit') == '365cb557d05ffa9d94e5d04b41596d08a3df0385'
    assert json.loads((root/'image-rootfs.json').read_text())['image_id']==expected_image
    wheel=Path(manifest['wheel']); sdk=Path(manifest['sdk_library'])
    assert wheel.parent==work/'wheels' and sdk.parent==work/'TileXR/install/lib64'
    assert digest(wheel)==manifest['wheel_sha256']=='fad434dba10a051f577750c9e88d34309c1b44c1ed4aedce0bcce6bc05f8819f'
    assert digest(sdk)==manifest['sdk_library_sha256']=='7b00ff01f464d7eb3844e6f1ef14eb36aa3e7dc0da819bd303b838ce1f22c259'
    with tarfile.open(archive,'r:') as tf:
        entries=json.load(tf.extractfile('manifest.json'))
        entry,=[item for item in entries if 'deepep_test:zzy' in (item.get('RepoTags') or [])]
        config=tf.extractfile(entry['Config']).read()
        assert 'sha256:'+hashlib.sha256(config).hexdigest()==expected_image
        meta=json.loads(config)
        layers=meta['rootfs']['diff_ids']
        assert len(entry['Layers'])==len(layers)
        layer_bytes=[tf.getmember(p).size for p in entry['Layers']]
    result['input']=dict(base=expected_image,archive=str(archive),layers=list(zip(layers,layer_bytes)),
                         volume_destinations=sorted((meta['config'].get('Volumes') or {}).keys()),
                         wheel=str(wheel),wheel_sha256=manifest['wheel_sha256'],sdk_sha256=manifest['sdk_library_sha256'],
                         parser_wheels=sorted(p.name for p in (work/'incoming').glob('tree_sitter*.whl')),
                         env_script=(work/'runtime.env.sh').is_file(),
                         src=(work/'DeepGEMM-Ascend/.git').exists(),
                         sdk_src=(work/'TileXR/source/.git').exists())
print(json.dumps(result))
'''


def ssh_options():
    # 沿用绿区客户端配置（agent、密钥、登录代理或已配置的 ASKPASS）。
    # 每条连接最多一次交互式认证，避免重复尝试。
    return ['-o','ConnectTimeout=10','-o','ConnectionAttempts=1',
            '-o','NumberOfPasswordPrompts=1','-o','StrictHostKeyChecking=accept-new',
            '-o','UpdateHostKeys=no','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=2']


def call(endpoint, command, stdin=None, timeout=720):
    env=os.environ.copy()
    opts=ssh_options()
    if env.get('SSH_ASKPASS'):
        env['SSH_ASKPASS_REQUIRE']='force'
    else:
        opts.extend(['-o','BatchMode=yes'])
    argv=['ssh',*opts]
    if endpoint:
        host,port=endpoint
        assert endpoint==SOURCE or endpoint in TARGETS
        # 显式给跳板和目标分别设置 SSH 选项及端口。
        proxy='ssh '+' '.join(opts)+' -p 8120 -W %h:%p '+JUMP
        argv.extend(['-o','ProxyCommand='+proxy,'-p',str(port),'root@'+host])
    else:
        argv.extend(['-p','8120',JUMP])
    r=subprocess.run([*argv,command],input=stdin or b'',capture_output=True,timeout=timeout,env=env)
    if r.returncode:
        err=r.stderr.decode(errors='replace').lower()
        reason=next((s for s in ('permission denied','host key verification failed',
                    'remote host identification has changed','connection refused','connection timed out',
                    'no route to host','assertionerror','filenotfounderror') if s in err),'remote command failed')
        raise RuntimeError(reason)
    return r.stdout.decode().strip()


def inspect(endpoint):
    try:
        host,port=endpoint
        label='source' if endpoint==SOURCE else 'target'
        data=json.loads(call(endpoint,shlex.join(['python3','-',host,TAG,label]),PROBE.encode()))
        assert data['host']==host
        return dict(status='ok',port=port,**data)
    except (OSError,ValueError,subprocess.SubprocessError,RuntimeError,AssertionError) as exc:
        return dict(host=endpoint[0],port=endpoint[1],status='failed',reason=str(exc)[:180])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',required=True,type=Path)
    args=p.parse_args()
    # 先验证一次跳板，再发起目标机连接。
    if call(None,'true'):
        raise RuntimeError('unexpected jump host reply')
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        rows=list(pool.map(inspect,[SOURCE,*TARGETS]))
    (args.args_file.parent/'inventory.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    source=rows[0]
    reference=dict(source.get('input',{}).pop('layers',[]))
    for row in rows:
        present=set(row.pop('stored_layers',[]))
        for field in ('base_image','tag_before'):
            if row.get(field):row[field].pop('layers',None)
        if reference and row['status']=='ok':
            row['base_layers_cached']=len(present & set(reference))
            row['base_layers_total']=len(reference)
            row['uncached_base_archive_bytes']=sum(size for layer,size in reference.items() if layer not in present)
    print(json.dumps(dict(inventory=rows, planned_tag=TAG, npu_workloads_started=False)))
    errors=[f"{r['host']}:{r['port']} {r.get('reason','shared bundle or runtime unavailable')}" for r in rows
            if r['status']!='ok' or not r.get('shared_build') or not (r.get('docker_ok') or r.get('runc'))]
    if errors:raise RuntimeError('; '.join(errors))

if __name__=='__main__':
    main()
