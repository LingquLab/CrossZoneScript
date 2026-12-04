"""只读检查HCCP设备枚举失败：同PID日志、host通信节点及容器RDMA库配置，不运行NPU。"""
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
receipt=json.loads((root/'.arcvexa/docker-validation'/runtime/'urma-tid-probe.json').read_text())
assert receipt['status']=='failed' and receipt['failed_stage']=='mc2_ep2_smoke'
assert receipt['devices_passed']==[0,1] and receipt['owned_container_stopped']
name=receipt['container']
def command(argv,allowed=(0,)):
    p=subprocess.run(argv,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
    assert p.returncode in allowed
    return p.returncode,p.stdout
def clean(line):
    line=re.sub(r'https?://[^\s\'"<>]+','<url>',line)
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f]','',line)[:500]
_,out=command(['docker','container','inspect',name])
container=json.loads(out)[0]
assert container['State']['Status']=='exited'
nodes=[]
for directory in ('/dev/infiniband','/sys/class/infiniband','/sys/class/infiniband_verbs'):
    path=Path(directory)
    entries=[]
    if path.is_dir():
        for node in sorted(path.iterdir())[:32]:
            info=node.stat()
            entries.append(dict(name=node.name,character_device=node.is_char_device(),major=os.major(info.st_rdev),minor=os.minor(info.st_rdev)))
    nodes.append(dict(path=directory,exists=path.is_dir(),entries=entries))
directories=[]
for directory in ('/usr/lib64','/usr/lib64/libibverbs','/etc/libibverbs.d'):
    path=Path(directory)
    names=[item.name for item in sorted(path.iterdir()) if re.search(r'ibverbs|rdma|mlx|hns|urma|ummu|\.driver$',item.name)] if path.is_dir() else []
    directories.append(dict(path=directory,exists=path.is_dir(),entries=names[:48]))
libraries=[]
for relative in ('aarch64-linux/lib64/libhccp.so','lib64/libhccp.so','aarch64-linux/lib64/libhccl.so'):
    path=Path('/usr/local/Ascend/cann-9.2.0')/relative
    if not path.is_file(): continue
    _,out=command(['strings',str(path.resolve())])
    selected=[line for line in out.decode(errors='replace').splitlines() if re.search(r'libibverbs|liburma|ibv_get_device|urma_get_device|/dev/|RsRdevInitWithBackupInfo|\.driver',line)]
    libraries.append(dict(path=str(path.resolve()),markers=[clean(line) for line in selected[:24]]))
copied=[]
for path in ('/etc/libibverbs.d','/usr/lib/aarch64-linux-gnu/libibverbs.so.1','/opt/arcvexa-host-libs/urma/urma'):
    rc,archive=command(['docker','cp','-L',name+':'+path,'-'],allowed=(0,1))
    info=dict(path=path,copy_exit_code=rc)
    if rc==0 and len(archive)<=16*1024*1024:
        entries=[]
        with tarfile.open(fileobj=io.BytesIO(archive),mode='r:*') as contents:
            for member in contents.getmembers()[:48]:
                if not member.isfile(): continue
                item=dict(name=Path(member.name).name,bytes=member.size)
                if member.size<16384 and member.name.endswith('.driver'):
                    item['configuration']=[clean(line) for line in contents.extractfile(member).read().decode(errors='replace').splitlines()[:8]]
                if 'libibverbs.so' in member.name and member.size<=2*1024*1024:
                    strings=[s.decode() for s in re.findall(rb'[\x20-\x7e]{5,}',contents.extractfile(member).read())]
                    item['markers']=[clean(line) for line in strings if re.search(r'/etc/|/usr/|IBV_|\.driver|hns|urma',line)][:20]
                entries.append(item)
        info['entries']=entries
    copied.append(info)
_,plog=command(['docker','cp',name+':/root/ascend/log/debug/plog','-'])
assert len(plog)<=16*1024*1024
logs=[]
with tarfile.open(fileobj=io.BytesIO(plog),mode='r:*') as archive:
    for member in sorted(archive.getmembers(),key=lambda item:item.name):
        if not member.isfile() or member.size>2*1024*1024: continue
        lines=archive.extractfile(member).read().decode(errors='replace').splitlines()
        first=next((i for i,line in enumerate(lines) if 'RsRdevInitWithBackupInfo' in line and 'dev_list' in line),None)
        if first is None: continue
        selected=[line for line in lines if re.search(r'(?i)(libibverbs|provider|dlopen|device list|dev_list|ibv_|\[WARN|\[WARNING)',line)]
        logs.append(dict(file=Path(member.name).name,first_error_context=[clean(line) for line in lines[max(0,first-10):first+6]],
                         enumeration_messages=[clean(line) for line in selected[:12]]))
        if len(logs)>=2: break
print(json.dumps(dict(read_only=True,container_started=False,npu_tests_run=False,container_state='exited',
    host_communication_nodes=nodes,host_library_directories=directories,hccp_library_markers=libraries,
    container_library_metadata=copied,plog_context=logs,previous_post_test_occupancy=receipt['post_test_occupancy']),ensure_ascii=True))
'''


def main(prefix='green-docker-hccp-metadata', target_hosts=None):
    parser = Parser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge参数JSON；仅接受空对象；只读保存日志、通信节点和库元数据')
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    base = Path.cwd()
    context = json.loads((base / 'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    assert context['hosts'] == HOSTS and context['target'] == TARGET
    targets = HOSTS if target_hosts is None else target_hosts
    assert targets and all(host in HOSTS for host in targets) and len(set(targets)) == len(targets)
    env = dict(os.environ)
    env['PATH'] = str(Path(context['ssh']).parent) + os.pathsep + env.get('PATH', '')

    def inspect(host):
        with (base / (prefix + '-' + host + '.log')).open('wb') as log:
            p = subprocess.run([context['ssh'], '-i', context['private_key_path'], '-o', 'IdentitiesOnly=yes',
                '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15', '-o', 'StrictHostKeyChecking=accept-new',
                'root@' + host, '/usr/bin/python3.11 -B -'], env=env, input=REMOTE.encode(),
                stdout=subprocess.PIPE, stderr=log, timeout=240)
            log.write(p.stdout)
        assert p.returncode == 0, 'hccp_metadata_inspection_failed'
        return dict(host=host, **json.loads(p.stdout))

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        report = dict(inspection_complete=True, read_only=True, hosts=list(pool.map(inspect, targets)))
    (base / (prefix + '-results.json')).write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True))


if __name__ == '__main__':
    main()
