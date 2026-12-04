"""只读检查上一轮启动器探针保存结果及对应容器错误；不启动容器、不执行NPU。"""
import concurrent.futures
import json
import os
from pathlib import Path
import re
import subprocess

from docker_green import HOSTS, TARGET, Parser
from docker_urma_launcher_probe import RUNTIME, TOOLING

REMOTE = r'''
import io,json,re,subprocess,sys,tarfile
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
runtime='8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa'
tooling=sys.argv[1]
variant=sys.argv[2]
assert (variant,tooling) in (('urma-launcher-probe','a967cb95fe4e3cf727a4aa33e8447509b714f596'),
    ('urma-tid-probe','2dd9a21a9fb441482ad7f4725d61bf9642d6c9b2'),
    ('rdma-hrn5-probe','379942e479be956b79e2e309ab0db573f60315bf'),
    ('rdma-mapped18-probe','379942e479be956b79e2e309ab0db573f60315bf'),
    ('rdma-enumerate63-probe','379942e479be956b79e2e309ab0db573f60315bf'))
label='mapped18' if variant=='rdma-mapped18-probe' else ('enumerate63' if variant=='rdma-enumerate63-probe' else 'launcher')
name='arc-vexa-docker-'+runtime[:12]+'-'+label+'-'+tooling[:7]
path=root/'.arcvexa/docker-validation'/runtime/(variant+'.json')
report=dict(read_only=True,container_started=False,npu_tests_run=False,receipt_exists=path.is_file())
def clean(line):
    line=re.sub(r'https?://[^\s\'"<>]+','<url>',line)
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f]','',line)[:500]
if path.is_file():
    receipt=json.loads(path.read_text())
    assert receipt['runtime_candidate']==runtime and receipt['host_tooling_commit']==tooling
    report['saved_receipt']=receipt
    log=Path(receipt['logs'])
    assert log.resolve().is_relative_to((root/'run/scripts').resolve())
    with log.open('rb') as stream:
        stream.seek(max(0,log.stat().st_size-131072))
        lines=stream.read().decode(errors='replace').splitlines()
    selected=[line for line in lines if re.search(r'(?i)(RuntimeError|ImportError|ModuleNotFound|OSError|AssertionError|ERROR|TsdOpen|Error response|failed|not found|cannot open)',line) and not line.startswith('Error response from daemon: No such container:')]
    report['error_excerpt']=[clean(line) for line in selected[-16:]]
    data=root/'run/docker'/(runtime[:12]+'-'+label+'-'+tooling[:7])
    ranks=[]
    for rank_path in sorted((data/'arcvexa').rglob('operator-rank-*.json'))[:4]:
        rank=json.loads(rank_path.read_text())
        ranks.append(dict(rank=rank['rank'],status=rank['status'],cleanup=rank['cleanup'],
                          error_excerpt=[clean(line) for line in rank.get('error','').splitlines()[:1]+rank.get('error','').splitlines()[-7:]]))
    report['rank_results']=ranks
p=subprocess.run(['docker','container','inspect',name],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
report['container_inspect_exit_code']=p.returncode
if p.returncode==0:
    container=json.loads(p.stdout)[0]
    report.update(container_state=container['State']['Status'],image_id=container['Image'],
                  privileged=container['HostConfig']['Privileged'],cap_add=container['HostConfig'].get('CapAdd'),
                  container_devices=container['HostConfig'].get('Devices'),
                  urma_mounts=[dict(source=item['Source'],destination=item['Destination'],read_only=not item['RW'])
                               for item in container['Mounts'] if 'urma' in item['Destination']])
    if container['State']['Status']=='exited':
        archive=subprocess.run(['docker','cp',name+':/root/ascend/log/debug/plog','-'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
        report['plog_copy_exit_code']=archive.returncode
        if archive.returncode==0 and len(archive.stdout)<=16*1024*1024:
            errors=[]
            with tarfile.open(fileobj=io.BytesIO(archive.stdout),mode='r:*') as contents:
                files=[item for item in contents.getmembers() if item.isfile() and item.size<=2*1024*1024]
                for member in sorted(files,key=lambda item:item.name)[:4]:
                    lines=contents.extractfile(member).read().decode(errors='replace').splitlines()
                    selected=[line for line in lines if re.search(r'(?i)(\bERROR\b|\bERR\b|fail)',line)]
                    errors.append(dict(file=Path(member.name).name,first_errors=[clean(line) for line in selected[:4]],
                                       last_errors=[clean(line) for line in selected[-3:]]))
            report['plog_errors']=errors
print(json.dumps(report,ensure_ascii=True))
'''


def main(tooling=TOOLING, variant='urma-launcher-probe'):
    parser = Parser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge参数JSON；仅接受空对象；只读已有结果')
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    assert (variant, tooling) in (('urma-launcher-probe', TOOLING),
        ('urma-tid-probe', '2dd9a21a9fb441482ad7f4725d61bf9642d6c9b2'),
        ('rdma-hrn5-probe', '379942e479be956b79e2e309ab0db573f60315bf'),
        ('rdma-mapped18-probe', '379942e479be956b79e2e309ab0db573f60315bf'),
        ('rdma-enumerate63-probe', '379942e479be956b79e2e309ab0db573f60315bf'))
    base = Path.cwd()
    execution = base / ('runs/green-arcvexa-docker-' + variant + '/1/execution')
    bridge = json.loads((execution / 'execution.json').read_text(encoding='utf-8'))
    assert bridge['status'] == 'EXITED' and bridge['exit_code'] == 1
    saved = json.loads((execution / 'stdout.log').read_text(encoding='utf-8'))
    assert saved['runtime_candidate'] == RUNTIME and saved['host_tooling_commit'] == tooling
    report = dict(inspection_complete=True, read_only=True, saved_result=saved, hosts=[])
    if saved.get('hosts'):
        context = json.loads((base / 'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
        assert context['hosts'] == HOSTS and context['target'] == TARGET
        env = dict(os.environ)
        env['PATH'] = str(Path(context['ssh']).parent) + os.pathsep + env.get('PATH', '')

        def inspect(host):
            with (base / ('green-docker-' + variant + '-inspect-' + host + '.log')).open('wb') as log:
                p = subprocess.run([context['ssh'], '-i', context['private_key_path'], '-o', 'IdentitiesOnly=yes',
                    '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15', '-o', 'StrictHostKeyChecking=accept-new',
                    'root@' + host, '/usr/bin/python3.11 -B - ' + tooling + ' ' + variant], env=env, input=REMOTE.encode(),
                    stdout=subprocess.PIPE, stderr=log, timeout=150)
                log.write(p.stdout)
            assert p.returncode == 0, 'saved_launcher_inspection_failed'
            return dict(host=host, **json.loads(p.stdout))

        targets = [item['host'] for item in saved['hosts']]
        assert targets == (HOSTS[:1] if variant == 'rdma-mapped18-probe' else (HOSTS[1:] if variant == 'rdma-enumerate63-probe' else HOSTS))
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            report['hosts'] = list(pool.map(inspect, targets))
    else:
        report['remote_connection_started'] = False
        path = base / ('green-docker-' + variant + '-driver.log')
        if path.is_file():
            with path.open('rb') as stream:
                stream.seek(max(0, path.stat().st_size - 8192))
                lines = stream.read().decode(errors='replace').splitlines()
            report['driver_error_excerpt'] = [re.sub(r'https?://[^\s\'"<>]+', '<url>', line)[:400] for line in lines[-8:]]
    (base / ('green-docker-' + variant + '-inspect-results.json')).write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True))


if __name__ == '__main__':
    main()
