"""把新MEM32全量数据导出至绿区电脑，校验八节点归档并生成三场景Markdown。"""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shutil
import statistics

from bandwidth_comparison import normalise,build_tables,csv_text,write_markdown_document
from pod_export_bandwidth_scan import extract_verified
from pod_transport import PodTransport
from scan_data_archive import sha256_file
from mem32_compact_report import write_compact_report


def main(args):
    export=Path(args['export_dir']);export.mkdir(parents=True,exist_ok=True)
    work=Path.cwd()/'mem32-data-export';work.mkdir(exist_ok=True)
    transport=PodTransport(args,work)
    report=dict(status='RUNNING',npu_test_run=False,run_id=args['run_id'],export_directory=str(export),nodes=[])
    def save():
        (work/'summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    save()
    try:
        helper=Path(__file__).with_name('mem32_data_export.py').read_text()
        prefix=helper+'\n'
        plan=transport.call(0,prefix+'print(json.dumps(export_plan('+repr(args['run_id'])+','+repr(args['deployment_id'])+')))\n',90,'mem32-export-plan')
        assert plan.get('status')=='PASS' and plan.get('transport_exit')==0,'EXPORT_SOURCE_NOT_VERIFIED'
        cases=plan['cases'];assert len(cases)==312
        archives=export/'archives';archives.mkdir(exist_ok=True)
        def collect(node):
            metadata=transport.call(node,prefix+'print(json.dumps(package_node('+','.join(repr(v) for v in (node,args['run_id'],plan['required'][str(node)]))+')))\n',180,'package-mem32')
            assert metadata.get('status')=='PACKAGED' and metadata.get('transport_exit')==0,'NODE_PACKAGE_FAILED'
            assert shutil.disk_usage(export).free>metadata['archive_bytes']+metadata['raw_bytes']+512*(1<<20)
            archive=archives/('node'+str(node)+'.tar.gz')
            if not archive.is_file() or sha256_file(archive)!=metadata['archive_sha256']:
                transport.download_file(node,metadata['archive'],archive,180)
            assert archive.stat().st_size==metadata['archive_bytes'] and sha256_file(archive)==metadata['archive_sha256']
            count=extract_verified(archive,export/'raw',node,metadata)
            receipt=dict(node=node,status='EXPORTED_VERIFIED',files=count,raw_bytes=metadata['raw_bytes'],sha256=metadata['archive_sha256'])
            (archives/('node'+str(node)+'.json')).write_text(json.dumps(receipt,indent=2))
            return receipt
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            for task in concurrent.futures.as_completed([pool.submit(collect,n) for n in range(8)]):
                report['nodes'].append(task.result());save()
        reports=export/'report';reports.mkdir(exist_ok=True)
        path=reports/'cases.json';path.write_text(json.dumps(cases,ensure_ascii=False,indent=2),encoding='utf-8')
        rows=normalise(cases);tables,pairs=build_tables(rows)
        (reports/'bandwidth_by_condition.csv').write_text(csv_text(rows,list(rows[0])),encoding='utf-8-sig')
        (reports/'bandwidth_pairs.csv').write_text(csv_text(pairs,list(pairs[0])),encoding='utf-8-sig')
        result=write_markdown_document(path,reports/'POD94_BANDWIDTH_DETAILS.md',implementation='mem32-ring8')
        total_window=sum(b['npu_window_seconds'] for b in plan['batches'])
        total_collection=sum(b['collection_seconds'] for b in plan['batches'])
        notes=('本轮从零重测312项Dispatch，没有沿用旧结果；全部payload校验通过。每项5轮热身、5轮测量。\n\n'
               f'6批NPU占用合计{total_window:.2f}秒，单批{min(b["npu_window_seconds"] for b in plan["batches"]):.2f}～{max(b["npu_window_seconds"] for b in plan["batches"]):.2f}秒；释放资源后收集合计{total_collection:.2f}秒。批间让出至少60秒。\n\n'
               'URMA路径沿用本次内核中的原实现，CQE错误状态检查和完成顺序语义尚未修改；结果表示当前实现的有效带宽，不代表物理链路带宽上限。\n\n')
        md=Path(result['file']);text=md.read_text(encoding='utf-8');text=text.replace('\n\n','\n\n'+notes,1);md.write_text(text,encoding='utf-8')
        metadata_keys=('run_id','deployment_id','baseline_revision','source_tree_sha256','overlay_files_sha256','artifacts','input_summary_sha256','input_manifest_sha256')
        provenance={k:plan[k] for k in metadata_keys}
        provenance.update(fresh_measurements=True,old_results_carried=0,implementation='mem32-ring8',batches=[{k:b.get(k) for k in ('execution','complete_cases','npu_window_seconds','collection_seconds')} for b in plan['batches']])
        (reports/'SOURCE_MANIFEST.json').write_text(json.dumps(provenance,indent=2),encoding='utf-8')
        result=write_compact_report(path,reports/'POD94_BANDWIDTH_REPORT.md',dict(provenance,batches=plan['batches']))
        md=Path(result['file'])
        shutil.copyfile(Path(__file__).with_name('bandwidth_comparison.py'),reports/'analyse_bandwidth.py')
        shutil.copyfile(Path(__file__).with_name('mem32_compact_report.py'),reports/'mem32_compact_report.py')
        manifest={p.relative_to(export).as_posix():dict(bytes=p.stat().st_size,sha256=sha256_file(p)) for p in reports.iterdir() if p.is_file()}
        (export/'REPORT_FILES.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
        (export/'README.md').write_text('# MEM32 Dispatch 全量重测\n\n打开 report/POD94_BANDWIDTH_REPORT.md。三个主场景分别是基础Dispatch、分组发送、比例分流；尾部分流在第三部分。\n\n312项全部为本轮新测量。raw/node0～node7包含本轮八节点原始日志、用例清单和JSON结果；archives保留压缩包和SHA256。原POD绝对路径中 /opt/tilexr-comm-nightly-86d5/X 对应 raw/nodeN/X。\n\n本次导出不运行NPU，不改变系统环境。旧版结果保留在原导出目录。\n',encoding='utf-8')
        groups={}
        for phase in ('base','groups32','groups64','ratio','tails'):
            vals=[r['total_gb_s_per_card'] for r in rows if r['phase']==phase]
            groups[phase]=dict(cases=len(vals),min=min(vals),median=statistics.median(vals),max=max(vals))
        examples=[{k:r[k] for k in ('phase','bs','row_bytes','world','group_mode','transport','total_gb_s_per_card','p50_us')} for r in rows
                  if r['phase']=='groups64' and r['bs'] in (32,256,1024) and r['row_bytes']==10240 and r['group_mode']=='flat64']
        report.update(status='EXPORTED_VERIFIED_REPORT_READY',cases_passed=312,cases_failed=0,cases_pending=0,
                      report_markdown=str(md),detail_rows=result['detail_rows'],sha256=sha256_file(md),
                      files=sum(n['files'] for n in report['nodes']),raw_bytes=sum(n['raw_bytes'] for n in report['nodes']),
                      bandwidth_by_phase=groups,representative_conditions=examples,
                      ratio_best_observed=result['ratio_best_observed'],
                      npu_window_total_seconds=total_window,collection_total_seconds=total_collection)
        report['nodes'].sort(key=lambda n:n['node']);save()
        (export/'EXPORT_SUMMARY.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    except Exception as exc:
        report.update(status='FAIL',reason=type(exc).__name__+':'+str(exc)[:220]);save();print(json.dumps(report));return 2
    print(json.dumps(report));return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
