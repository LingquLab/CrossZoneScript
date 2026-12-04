"""只读提取UMMU库设备路径、初始化线索及本轮PID日志；不启动容器或NPU任务。"""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess

from docker_green import HOSTS, TARGET, Parser

REMOTE = r'''
import io,json,os,re,subprocess,tarfile
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
runtime='8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa'
receipt=json.loads((root/'.arcvexa/docker-validation'/runtime/'urma-launcher-probe.json').read_text())
assert receipt['status']=='failed' and receipt['failed_stage']=='set_device_0' and receipt['owned_container_stopped']
name=receipt['container']
def command(argv):
    p=subprocess.run(argv,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
    assert p.returncode==0
    return p.stdout
def clean(line):
    line=re.sub(r'https?://[^\s\'"<>]+','<url>',line)
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f]','',line)[:500]
container=json.loads(command(['docker','container','inspect',name]))[0]
assert container['State']['Status']=='exited' and container['Image']==receipt['image_id']
library=Path('/usr/lib64/libummu.so.1').resolve()
assert library.is_file()
strings=command(['strings',str(library)]).decode(errors='replace').splitlines()
selected=[line for line in strings if re.search(r'/dev/|/sys/|mapt|UMMU|[Ff]ailed|[Ff]ail to|[Oo]pen.*fail|init.*fail',line)]
symbols=command(['nm','-D','--defined-only',str(library)]).decode(errors='replace').splitlines()
symbols=[line for line in symbols if re.search(r'init|mapt|open|alloc.*tid|mmap|constructor|token',line,re.I)]
nodes=[]
for path in sorted(Path('/dev').iterdir()):
    if not re.match(r'ummu|ub|hisi_soc',path.name): continue
    children=sorted(path.iterdir())[:32] if path.is_dir() else [path]
    for node in children:
        info=node.stat()
        nodes.append(dict(path=str(node),character_device=node.is_char_device(),major=os.major(info.st_rdev),minor=os.minor(info.st_rdev)))
plog=command(['docker','cp',name+':/root/ascend/log/debug/plog','-'])
assert len(plog)<=16*1024*1024
logs=[]
with tarfile.open(fileobj=io.BytesIO(plog),mode='r:*') as archive:
    for member in sorted(archive.getmembers(),key=lambda item:item.name):
        if not member.isfile() or member.size>2*1024*1024: continue
        lines=archive.extractfile(member).read().decode(errors='replace').splitlines()
        relevant=[(i,line) for i,line in enumerate(lines) if re.search(r'UMMU|mapt|alloc.*tid|alloc.*token|udma_u_alloc',line,re.I)]
        indices=set()
        for i,line in relevant[:12]: indices.update(range(max(0,i-2),min(len(lines),i+3)))
        logs.append(dict(file=Path(member.name).name,initialization_context=[clean(lines[i]) for i in sorted(indices)[:36]]))
        if len(logs)>=4: break
package=command(['rpm','-qf',str(library)]).decode().strip()
print(json.dumps(dict(read_only=True,container_started=False,npu_tests_run=False,container_state='exited',
    library=str(library),library_package=package,library_markers=[clean(line) for line in selected[:64]],
    library_symbols=[clean(line) for line in symbols[:32]],host_nodes=nodes[:64],plog_context=logs,
    previous_post_test_occupancy=receipt['post_test_occupancy']),ensure_ascii=True))
'''


def main():
    parser = Parser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge参数JSON；仅接受空对象；默认只读库元数据和已保存日志')
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    base = Path.cwd()
    context = json.loads((base / 'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    assert context['hosts'] == HOSTS and context['target'] == TARGET
    env = dict(os.environ)
    env['PATH'] = str(Path(context['ssh']).parent) + os.pathsep + env.get('PATH', '')

    def inspect(host):
        with (base / ('green-docker-ummu-metadata-' + host + '.log')).open('wb') as log:
            p = subprocess.run([context['ssh'], '-i', context['private_key_path'], '-o', 'IdentitiesOnly=yes',
                '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15', '-o', 'StrictHostKeyChecking=accept-new',
                'root@' + host, '/usr/bin/python3.11 -B -'], env=env, input=REMOTE.encode(),
                stdout=subprocess.PIPE, stderr=log, timeout=180)
            log.write(p.stdout)
        assert p.returncode == 0, 'ummu_metadata_inspection_failed'
        return dict(host=host, **json.loads(p.stdout))

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        report = dict(inspection_complete=True, read_only=True, hosts=list(pool.map(inspect, HOSTS)))
    (base / 'green-docker-ummu-metadata-results.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True))


if __name__ == '__main__':
    main()
