"""将八节点扫描原始数据导出至绿区电脑，校验后生成按条件比较的离线报告。"""
import argparse
import concurrent.futures
import hashlib
import json
import ntpath
import os
from pathlib import Path,PurePosixPath
import shutil
import tarfile

from bandwidth_comparison import write_comparison
from pod_transport import PodTransport
from scan_data_archive import sha256_file


ROOT='/opt/tilexr-comm-nightly-86d5'


def windows_extended_name(path):
    """仅改变本进程传给文件API的路径，不修改Windows注册表或系统设置。"""
    if path.startswith("\\\\?\\"):return path
    assert ntpath.isabs(path)
    return "\\\\?\\UNC\\"+path[2:] if path.startswith("\\\\") else "\\\\?\\"+path


def extract_verified(archive,directory,node,metadata):
    directory=Path(directory).absolute()
    if os.name=='nt':directory=Path(windows_extended_name(str(directory)))
    directory.mkdir(parents=True,exist_ok=True)
    with tarfile.open(archive) as bundle:
        members=bundle.getmembers();paths=set()
        for member in members:
            path=PurePosixPath(member.name)
            assert member.isfile() and not path.is_absolute() and '..' not in path.parts and path.parts[0]=='node'+str(node) and '\\' not in member.name and ':' not in member.name,'UNSAFE_ARCHIVE_MEMBER'
            assert member.name not in paths,'DUPLICATE_ARCHIVE_MEMBER';paths.add(member.name)
        name='node'+str(node)+'/RAW_MANIFEST.json';stream=bundle.extractfile(name);assert stream is not None
        with stream:manifest=json.load(stream)
        assert manifest['node']==node and manifest['run_id']==metadata['run_id']
        entries={e['path']:e for e in manifest['files']};assert set(entries)|{name}==paths and len(entries)==metadata['file_count']
        assert sum(e['bytes'] for e in entries.values())==metadata['raw_bytes']
        for member in members:
            target=directory/member.name
            assert target.resolve().is_relative_to(directory.resolve()),'EXTRACTION_OUTSIDE_EXPORT'
            target.parent.mkdir(parents=True,exist_ok=True);temporary=target.with_suffix(target.suffix+'.part');digest=hashlib.sha256();total=0
            source=bundle.extractfile(member);assert source is not None
            with source,temporary.open('wb') as output:
                for block in iter(lambda:source.read(1024*1024),b''):output.write(block);digest.update(block);total+=len(block)
            if member.name in entries:
                expected=entries[member.name];assert total==expected['bytes'] and digest.hexdigest()==expected['sha256'],'EXTRACTED_FILE_HASH_MISMATCH'
            temporary.replace(target)
    return len(entries)


def main(args):
    export=Path(args['export_dir']);export.mkdir(parents=True,exist_ok=True)
    work=Path.cwd()/'bandwidth-data-export';transport=PodTransport(args,work)
    source=Path(__file__).with_name('scan_data_archive.py').read_text();run=args['run_id'];identifier=args['export_id']
    report=dict(status='RUNNING',run_id=run,export_directory=str(export.resolve()),npu_test_run=False,nodes=[])
    def save():(work/'summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    save()
    prefix="__name__='scan_data_archive'\n"+source+'\n'
    plan=transport.call(0,prefix+'print(json.dumps(export_plan('+repr(ROOT)+','+repr(run)+')))\n',45,'export-plan')
    assert plan.get('status')=='PASS' and plan.get('transport_exit')==0,'EXPORT_PLAN_FAILED'
    assert plan['cases_passed']==315 and plan['cases_pending']==5,'SOURCE_PROGRESS_CHANGED'
    archives=export/'archives';archives.mkdir(exist_ok=True)
    def collect(node):
        code=prefix+'result=package_node('+','.join(repr(v) for v in (ROOT,node,run,identifier,plan['required'][str(node)],plan['report_relative']))+');print(json.dumps(result))\n'
        metadata=transport.call(node,code,240,'package-results')
        assert metadata.get('status')=='PACKAGED' and metadata.get('transport_exit')==0,'PACKAGE_FAILED_NODE_'+str(node)
        available=shutil.disk_usage(export).free
        assert available>metadata['archive_bytes']+metadata['raw_bytes']+512*(1<<20),'GREEN_EXPORT_DISK_SPACE_LOW'
        path=archives/('node'+str(node)+'.tar.gz')
        if not path.is_file() or path.stat().st_size!=metadata['archive_bytes'] or sha256_file(path)!=metadata['archive_sha256']:
            transport.download_file(node,metadata['archive'],path,240)
        assert path.stat().st_size==metadata['archive_bytes'] and sha256_file(path)==metadata['archive_sha256'],'DOWNLOADED_ARCHIVE_HASH_MISMATCH'
        count=extract_verified(path,export/'raw',node,metadata)
        receipt=dict(node=node,status='EXPORTED_VERIFIED',files=count,raw_bytes=metadata['raw_bytes'],archive_bytes=metadata['archive_bytes'],sha256=metadata['archive_sha256'])
        (archives/('node'+str(node)+'.json')).write_text(json.dumps(receipt,indent=2));return receipt
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            for future in concurrent.futures.as_completed([pool.submit(collect,n) for n in range(8)]):report['nodes'].append(future.result());save()
        raw_report=export/'raw/node0'/plan['report_relative'];reports=export/'report';reports.mkdir(exist_ok=True)
        for name,digest in json.loads((raw_report/'FILES.json').read_text(encoding='utf-8')).items():
            assert Path(name).name==name and sha256_file(raw_report/name)==digest,'ORIGINAL_REPORT_FILE_HASH_MISMATCH'
        for path in raw_report.iterdir():
            if path.is_file():shutil.copyfile(path,reports/path.name)
        report['comparison']=write_comparison(reports/'cases.json',reports)
        shutil.copyfile(Path(__file__).with_name('bandwidth_comparison.py'),reports/'analyse_bandwidth.py')
        files={str(p.relative_to(export)):dict(bytes=p.stat().st_size,sha256=sha256_file(p)) for p in sorted(reports.iterdir()) if p.is_file()}
        (export/'REPORT_FILES.json').write_text(json.dumps(files,ensure_ascii=False,indent=2),encoding='utf-8')
        readme='''# POD94 扫描数据与带宽对比报告

优先打开 report/BANDWIDTH_COMPARISON.html（离线图表和条件对比表），或 report/BANDWIDTH_COMPARISON.md。
report/bandwidth_by_condition.csv 含全部320项配置及CLOS、FullMesh、总带宽；其余CSV给出逐对变化、各条件最高已测带宽。
315项通过、5项待跑；待跑数据不按0带宽处理。

raw/node0～node7 已解压八节点原始rank日志、TSV用例清单、逐例结果及相关检查点。
原始目录包含中断批次；正式采纳的结果以 report/cases.json 为准，来源运行和日志位置逐项保留。
原日志位置 /opt/tilexr-comm-nightly-86d5/X 在本地对应 raw/nodeN/X。
archives 内保留各节点下载压缩包、字节数和SHA256校验信息；REPORT_FILES.json记录报告文件散列。
仅导出测试结果，不包含SSH私钥、密码文档或环境配置。此次导出不运行NPU。

报告可用系统Python重新生成：在report目录执行 python analyse_bandwidth.py。无需第三方Python包或网络。
'''
        (export/'README.md').write_text(readme,encoding='utf-8');report.update(status='EXPORTED_WITH_COMPARISON_REPORT',files=sum(n['files'] for n in report['nodes']),
            raw_bytes=sum(n['raw_bytes'] for n in report['nodes']),report_html=str((reports/'BANDWIDTH_COMPARISON.html').resolve()),report_markdown=str((reports/'BANDWIDTH_COMPARISON.md').resolve()),cases_passed=315,cases_pending=5)
        report['nodes'].sort(key=lambda r:r['node']);save();(export/'EXPORT_SUMMARY.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    except Exception as exc:
        report.update(status='FAIL',reason=type(exc).__name__+':'+str(exc)[:180]);save();print(json.dumps(report));return 2
    output={k:v for k,v in report.items() if k!='comparison'}
    output['comparison_tables']=report['comparison']['tables'];print(json.dumps(output));return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
