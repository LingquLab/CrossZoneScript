"""只读提取memory构建/正确性保存证据，不重复构建或NPU运行。"""
import docker_hccp_metadata_inspect as inspector

inspector.REMOTE = r'''
import json,re,subprocess
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
runtime='8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa'
receipt_path=root/'.arcvexa/docker-validation'/runtime/'tilexr-memory-probe.json'
report=dict(read_only=True,container_started=False,npu_tests_run=False,receipt_exists=receipt_path.is_file())
def clean(line):
    line=re.sub(r'https?://[^\s\'"<>]+','<url>',line)
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f]','',line)[:400]
if receipt_path.is_file():
    receipt=json.loads(receipt_path.read_text())
    assert receipt['runtime_candidate']==runtime and receipt['implementation']=='memory'
    report['saved_receipt']=receipt
    path=Path(receipt['logs'])
    assert path.resolve().is_relative_to((root/'run/scripts').resolve())
    with path.open('rb') as stream:
        stream.seek(max(0,path.stat().st_size-131072))
        lines=stream.read().decode(errors='replace').splitlines()
    selected=[line for line in lines if re.search(r'(?i)(CMake Error|error:|undefined reference|not found|No such file|failed|FAIL|validation PASS)',line) and not line.startswith('[CMD]') and not line.startswith('Error response from daemon: No such container:')]
    report['build_error_excerpt']=[clean(line) for line in selected[-18:]]
    data=root/'run/docker'/(runtime[:12]+'-tilexr-memory')
    ranks=[]
    for path in sorted((data/'arcvexa').rglob('rank-*.log'))[:4]:
        with path.open('rb') as stream:
            stream.seek(max(0,path.stat().st_size-32768))
            lines=stream.read().decode(errors='replace').splitlines()
        selected=[line for line in lines if re.search(r'(?i)(validation|error|fail|TileXRComm|unsupported|not support)',line)]
        ranks.append(dict(file=path.name,excerpt=[clean(line) for line in selected[-12:]]))
    report['rank_logs']=ranks
    p=subprocess.run(['docker','container','inspect',receipt['container']],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
    report['container_inspect_exit_code']=p.returncode
    if p.returncode==0:
        container=json.loads(p.stdout)[0]
        report.update(container_state=container['State']['Status'],container_pid=container['State']['Pid'],image_id=container['Image'])
else:
    report['reason']='probe_failed_before_receipt_claim'
print(json.dumps(report,ensure_ascii=True))
'''


if __name__ == '__main__':
    inspector.main(prefix='green-docker-tilexr-memory-inspect')
