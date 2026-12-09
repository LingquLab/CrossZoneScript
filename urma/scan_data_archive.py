"""在测试节点打包扫描原始文件；只选择结果目录，不包含认证文件或环境配置。"""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tarfile


def sha256_file(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block)
    return digest.hexdigest()


def export_plan(root,run_id):
    root=Path(root);assert re.fullmatch('[A-Za-z0-9_.-]{1,60}',run_id)
    assert not (root/'state/nightly-suite.active.json').exists() and not (root/'short-watch/active.lock').exists(),'CONTROLLER_ACTIVE'
    latest=json.loads((root/'reports/LATEST.json').read_text());assert latest['run_id']==run_id
    report=Path(latest['report_directory']);relative=report.relative_to(root)
    assert len(relative.parts)==2 and relative.parts[0]=='reports'
    records=json.loads((report/'cases.json').read_text());assert len(records)==320
    required={str(n):set() for n in range(8)}
    for item in records:
        if item['status']!='PASS':continue
        for node,folder in item['logs'].items():
            assert node in required
            path=Path(folder).relative_to(root)
            assert path.parts[0]=='suites' and 'results' in path.parts and 'watch' in path.parts
            assert any(part.startswith('pod94-batch-') for part in path.parts),'UNEXPECTED_MEASURED_RUN'
            required[node].add(path.as_posix())
    return dict(node=0,status='PASS',run_id=run_id,report_relative=relative.as_posix(),cases_passed=sum(r['status']=='PASS' for r in records),
                cases_pending=sum(r['status'] not in ('PASS','FAIL') for r in records),required={n:sorted(paths) for n,paths in required.items()})


def package_node(root,node,run_id,export_id,required,report_relative):
    root=Path(root);assert node in range(8) and re.fullmatch('[A-Za-z0-9_.-]{1,70}',export_id)
    assert re.fullmatch('[A-Za-z0-9_.-]{1,60}',run_id)
    assert not (root/'state/nightly-suite.active.json').exists(),'CONTROLLER_ACTIVE'
    destination=root/'exports'/export_id;destination.mkdir(parents=True,exist_ok=True)
    receipt=destination/('node'+str(node)+'.json');archive=destination/('node'+str(node)+'.tar.gz')
    if receipt.exists():
        saved=json.loads(receipt.read_text());assert saved['run_id']==run_id and saved['required_folders']==required and saved['report_relative']==report_relative,'EXPORT_SOURCE_CHANGED'
        assert archive.stat().st_size==saved['archive_bytes'] and sha256_file(archive)==saved['archive_sha256'],'CACHED_ARCHIVE_CHANGED'
        return saved
    lock=destination/('node'+str(node)+'.lock');fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
    try:
        for folder in required:
            relative=Path(folder);assert not relative.is_absolute() and '..' not in relative.parts
            directory=root/relative;assert directory.is_dir() and directory.resolve().is_relative_to(root.resolve()),'RAW_FOLDER_MISSING'
            for rank in range(node*8,(node+1)*8):
                paths=list(directory.rglob('rank'+str(rank)+'.log'))
                assert len(paths)==1 and paths[0].is_file() and paths[0].stat().st_size>0,'ACCEPTED_RANK_LOG_MISSING'
        files=set()
        def collect(directory):
            if not directory.is_dir():return
            for path in directory.rglob('*'):
                assert not path.is_symlink(),'SYMLINK_IN_RESULT_DATA'
                if path.is_file() and path.suffix in ('.json','.log','.tsv','.csv','.txt'):files.add(path)
        for suite in (root/'suites').iterdir():
            if not suite.is_dir():continue
            for directory in (suite/'results/watch').glob('pod94-batch-*'):collect(directory)
            for directory in (suite/'watch-receipts').glob('pod94-batch-*'):collect(directory)
        if node==0:
            for pattern in ('all-nightly-pod94-batch-*','dispatch-nightly-pod94-batch-*'):
                for directory in (root/'state').glob(pattern):
                    for name in ('summary.json','results.csv','failures.json'):
                        path=directory/name
                        if path.is_file():files.add(path)
            report=root/report_relative
            assert report.resolve().is_relative_to((root/'reports').resolve())
            for name in ('REPORT.md','results.csv','pending.csv','comparisons.csv','ratio_best_observed.csv','cases.json','summary.json','SOURCE_MANIFEST.json','FILES.json','regenerate_report.py'):
                path=report/name;assert path.is_file();files.add(path)
            path=root/'controller/nightly_cases.json';assert path.is_file();files.add(path)
        assert files and len(files)<=25000
        assert sum(p.stat().st_size for p in files)<=2*(1<<30),'RAW_EXPORT_EXCEEDS_2GIB_PER_NODE'
        entries=[];temporary=archive.with_suffix('.gz.tmp')
        with tarfile.open(temporary,'w:gz',compresslevel=3) as bundle:
            for path in sorted(files):
                assert not path.is_symlink() and path.resolve().is_relative_to(root.resolve())
                relative=path.relative_to(root).as_posix();assert all(part not in ('.ssh','controller-state') for part in path.parts)
                assert path.stat().st_size<=64*(1<<20),'RESULT_FILE_EXCEEDS_64MIB'
                before=path.stat();content=path.read_bytes();after=path.stat()
                assert (before.st_size,before.st_mtime_ns)==(after.st_size,after.st_mtime_ns),'RESULT_CHANGED_DURING_EXPORT'
                member='node'+str(node)+'/'+relative;info=tarfile.TarInfo(member);info.size=len(content);info.mode=0o600
                bundle.addfile(info,io.BytesIO(content));entries.append(dict(path=member,bytes=len(content),sha256=hashlib.sha256(content).hexdigest()))
            manifest=dict(node=node,run_id=run_id,required_folders=required,report_relative=report_relative,files=entries)
            content=json.dumps(manifest,ensure_ascii=False,indent=2).encode();info=tarfile.TarInfo('node'+str(node)+'/RAW_MANIFEST.json');info.size=len(content);info.mode=0o600
            bundle.addfile(info,io.BytesIO(content))
        temporary.replace(archive)
        result=dict(node=node,status='PACKAGED',run_id=run_id,archive=str(archive),archive_bytes=archive.stat().st_size,archive_sha256=sha256_file(archive),
                    raw_bytes=sum(e['bytes'] for e in entries),file_count=len(entries),required_folders=required,report_relative=report_relative,npu_test_run=False)
        receipt.write_text(json.dumps(result,indent=2));return result
    finally:lock.unlink(missing_ok=True)
