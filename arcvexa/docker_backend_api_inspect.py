"""只读提取指定后端API构建、导入、rank及plog保存证据；默认TileXR。"""
import docker_hccp_metadata_inspect as inspector

REMOTE = r'''
import io,json,re,subprocess,tarfile
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
runtime='8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa'
assert BACKEND in ('tilexr','deepep-lueelu','deepep-ascend')
path=root/'.arcvexa/docker-validation'/runtime/('api-'+BACKEND+SUFFIX+'.json')
report=dict(read_only=True,container_started=False,npu_tests_run=False,backend=BACKEND,receipt_exists=path.is_file())
def clean(line):
    line=re.sub(r'https?://[^\s\'"<>]+','<url>',line)
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f]','',line)[:400]
if path.is_file():
    receipt=json.loads(path.read_text())
    assert receipt['backend']==BACKEND and receipt['runtime_candidate']==runtime
    report['saved_receipt']=receipt
    path=Path(receipt['logs'])
    assert path.resolve().is_relative_to((root/'run/scripts').resolve())
    with path.open('rb') as stream:
        stream.seek(max(0,path.stat().st_size-131072))
        lines=stream.read().decode(errors='replace').splitlines()
    selected=[line for line in lines if re.search(r'(?i)(CMake Error|error:|undefined reference|not found|No such file|failed|FAIL|RuntimeError|ImportError|ModuleNotFound|ValueError)',line)
              and not line.startswith('[CMD]') and not line.startswith('Error response from daemon: No such container:')]
    report['error_excerpt']=[clean(line) for line in selected[-18:]]
    data=root/'run/docker'/(runtime[:12]+'-api-'+BACKEND)
    ranks=[]
    for path in sorted((data/'arcvexa').rglob('operator-rank-*.json'))[:4]:
        item=json.loads(path.read_text())
        lines=item.get('error','').splitlines()
        ranks.append(dict(rank=item['rank'],status=item['status'],cleanup=item['cleanup'],error_excerpt=[clean(line) for line in lines[:1]+lines[-7:]]))
    report['rank_results']=ranks
    p=subprocess.run(['docker','container','inspect',receipt['container']],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
    report['container_inspect_exit_code']=p.returncode
    if p.returncode==0:
        container=json.loads(p.stdout)[0]
        report.update(container_state=container['State']['Status'],container_pid=container['State']['Pid'],image_id=container['Image'])
        if container['State']['Status']=='exited' and receipt.get('npu_tests_run'):
            p=subprocess.run(['docker','cp',receipt['container']+':/root/ascend/log/debug/plog','-'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
            report['plog_copy_exit_code']=p.returncode
            if p.returncode==0 and len(p.stdout)<=16*1024*1024:
                errors=[]
                with tarfile.open(fileobj=io.BytesIO(p.stdout),mode='r:*') as archive:
                    for member in sorted(archive.getmembers(),key=lambda item:item.name):
                        if not member.isfile() or member.size>2*1024*1024: continue
                        lines=archive.extractfile(member).read().decode(errors='replace').splitlines()
                        selected=[line for line in lines if re.search(r'(?i)(\bERROR\b|\bERR\b|fail)',line)]
                        errors.append(dict(file=Path(member.name).name,first_errors=[clean(line) for line in selected[:4]],last_errors=[clean(line) for line in selected[-3:]]))
                        if len(errors)>=4: break
                report['plog_errors']=errors
print(json.dumps(report,ensure_ascii=True))
'''


def main(backend='tilexr', run_built=False):
    assert backend in ('tilexr','deepep-lueelu','deepep-ascend')
    suffix='-run' if run_built else ''
    inspector.REMOTE='BACKEND = '+repr(backend)+'\nSUFFIX = '+repr(suffix)+'\n'+REMOTE
    inspector.main(prefix='green-docker-api-'+backend+suffix+'-inspect')


if __name__ == '__main__':
    main()
