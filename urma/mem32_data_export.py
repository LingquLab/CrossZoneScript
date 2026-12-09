"""在POD只读取本轮检查点和结果目录，生成可在绿区校验的逐文件归档。"""
import hashlib
import io
import json
from pathlib import Path
import re
import tarfile

BASE=Path('/opt/tilexr-comm-nightly-86d5')
HOME=BASE/'mem32-bulk'
SUITE=BASE/'mem32-canary/suites/589a3af5ca92'


def sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as f:
        for data in iter(lambda:f.read(1<<20),b''):digest.update(data)
    return digest.hexdigest()


def export_plan(run_id,deployment):
    assert re.fullmatch('[A-Za-z0-9_.-]{1,64}',run_id)
    root=HOME/'state'/('dispatch-nightly-'+run_id)
    assert not (root/'active.lock').exists(),'CONTROLLER_ACTIVE'
    summary=json.loads((root/'summary.json').read_text())
    assert summary['run_id']==run_id and summary['deployment_id']==deployment
    assert summary['status']=='PASS' and summary['cases_passed']==312 and not summary['cases_failed'] and not summary['cases_pending']
    assert len(summary['cases'])==312 and summary.get('cases_carried',0)==0
    clean=summary['cleanup'];assert len(clean)==8 and all(n.get('status')=='PASS' and n.get('owned_remaining')==0 for n in clean)
    manifest=json.loads((HOME/'MANIFEST.json').read_text());assert manifest['deployment_id']==deployment
    required={str(n):set() for n in range(8)};records=[]
    for name,item in summary['cases'].items():
        assert item['status']=='PASS' and item['measured_run_id']==run_id and item['measured_deployment_id']==deployment
        assert set(item['logs'])=={str(n) for n in range(item['nodes'])}
        record=dict(item,name=name,suite='dispatch',source_revision=summary['revision'],implementation='mem32-ring8')
        records.append(record)
        for node,folder in item['logs'].items():
            p=Path(folder);relative=p.relative_to(SUITE/'results/watch'/run_id)
            assert len(relative.parts)==1 and re.fullmatch('batch[0-9]{4}-[a-z0-9]+',relative.name)
            required[node].add(p.relative_to(BASE).as_posix())
    return dict(status='PASS',node=0,run_id=run_id,deployment_id=deployment,cases=records,
                baseline_revision=manifest['baseline_revision'],source_tree_sha256=manifest['source_tree_sha256'],
                overlay_files_sha256=manifest['overlay_files_sha256'],artifacts=manifest['artifacts'],
                required={n:sorted(v) for n,v in required.items()},input_summary_sha256=sha(root/'summary.json'),
                input_manifest_sha256=sha(HOME/'MANIFEST.json'),
                batches=[{k:b.get(k) for k in ('execution','complete_cases','npu_window_seconds','collection_seconds')} for b in summary['attempts']],
                npu_test_run=False)


def package_node(node,run_id,required):
    assert node in range(8) and re.fullmatch('[A-Za-z0-9_.-]{1,64}',run_id)
    assert required and len(set(required))==len(required)
    destination=BASE/'exports'/run_id;destination.mkdir(parents=True,exist_ok=True)
    receipt=destination/('node'+str(node)+'.json');archive=destination/('node'+str(node)+'.tar.gz')
    if receipt.is_file():
        saved=json.loads(receipt.read_text())
        assert saved['run_id']==run_id and saved['required']==required
        assert archive.stat().st_size==saved['archive_bytes'] and sha(archive)==saved['archive_sha256']
        return saved
    files=set()
    for folder in required:
        p=BASE/folder
        assert p.resolve().is_relative_to((SUITE/'results/watch'/run_id).resolve()) and p.is_dir()
        for rank in range(node*8,(node+1)*8):
            logs=list(p.rglob('rank'+str(rank)+'.log'))
            assert len(logs)==1 and logs[0].stat().st_size>0,'ACCEPTED_RANK_LOG_MISSING'
        for path in p.rglob('*'):
            assert not path.is_symlink(),'SYMLINK_IN_RESULTS'
            if path.is_file() and path.suffix in ('.json','.log','.tsv','.csv','.txt'):files.add(path)
    receipts=SUITE/'watch-receipts'/run_id
    if receipts.is_dir():files.update(p for p in receipts.glob('*.json') if p.is_file())
    if node==0:
        state=HOME/'state'/('dispatch-nightly-'+run_id)
        assert not (state/'active.lock').exists(),'CONTROLLER_ACTIVE'
        files.update(state/name for name in ('summary.json','results.csv','failures.json'))
        files.update(HOME/name for name in ('MANIFEST.json','latest.json'))
    assert 0<len(files)<20000 and sum(p.stat().st_size for p in files)<2*(1<<30)
    entries=[];temporary=archive.with_suffix('.gz.part')
    with tarfile.open(temporary,'w:gz',compresslevel=3) as tar:
        for path in sorted(files):
            assert path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(BASE)
            assert path.stat().st_size<64*(1<<20)
            before=path.stat();data=path.read_bytes();after=path.stat()
            assert (before.st_size,before.st_mtime_ns)==(after.st_size,after.st_mtime_ns),'RESULT_CHANGED'
            name='node'+str(node)+'/'+path.relative_to(BASE).as_posix()
            info=tarfile.TarInfo(name);info.mode=0o600;info.size=len(data);tar.addfile(info,io.BytesIO(data))
            entries.append(dict(path=name,bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
        data=json.dumps(dict(node=node,run_id=run_id,files=entries),indent=2).encode()
        info=tarfile.TarInfo('node'+str(node)+'/RAW_MANIFEST.json');info.size=len(data);info.mode=0o600
        tar.addfile(info,io.BytesIO(data))
    temporary.replace(archive)
    result=dict(status='PACKAGED',node=node,run_id=run_id,required=required,archive=str(archive),
                archive_bytes=archive.stat().st_size,archive_sha256=sha(archive),file_count=len(entries),
                raw_bytes=sum(e['bytes'] for e in entries),npu_test_run=False)
    receipt.write_text(json.dumps(result,indent=2))
    return result
