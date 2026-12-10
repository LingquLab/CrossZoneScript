"""导出共核108项原始结果并生成中文对比报告。"""
import argparse,concurrent.futures,json,shutil
from pathlib import Path
from pod_transport import PodTransport
from pod_export_bandwidth_scan import extract_verified
from scan_data_archive import sha256_file
from shared_compact_report import write_report

def main(args):
 export=Path(args['export_dir']);export.mkdir(parents=True,exist_ok=True);work=Path.cwd()/'shared-data-export';work.mkdir(exist_ok=True);transport=PodTransport(args,work)
 helper=Path(__file__).with_name('shared_data_export.py').read_text();prefix=helper+'\n';run=args['run_id'];deployment=args['deployment_id']
 plan=transport.call(0,prefix+f'print(json.dumps(export_plan({run!r},{deployment!r})))\n',90,'shared-export-plan');assert plan.get('status')=='PASS' and plan.get('transport_exit')==0 and len(plan['cases'])==108
 (export/'archives').mkdir(exist_ok=True)
 def collect(node):
  meta=transport.call(node,prefix+f'print(json.dumps(package_node({node!r},{run!r},{plan["required"][str(node)]!r})))\n',180,'package-shared')
  assert meta.get('status')=='PACKAGED' and meta.get('transport_exit')==0
  archive=export/'archives'/('node'+str(node)+'.tar.gz');transport.download_file(node,meta['archive'],archive,180);assert sha256_file(archive)==meta['archive_sha256']
  count=extract_verified(archive,export/'raw',node,meta);(export/'archives'/('node'+str(node)+'.json')).write_text(json.dumps(meta,indent=2));return dict(node=node,status='EXPORTED_VERIFIED',files=count,raw_bytes=meta['raw_bytes'],sha256=meta['archive_sha256'])
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(collect,range(8)))
 reports=export/'report';reports.mkdir(exist_ok=True);(reports/'cases.json').write_text(json.dumps(plan['cases'],ensure_ascii=False,indent=2),encoding='utf-8')
 metadata=dict(run_id=run,deployment_id=deployment,batches=[{k:b.get(k) for k in ('execution','complete_cases','npu_window_seconds','collection_seconds')} for b in plan['batches']])
 result=write_report(reports/'cases.json',reports/'POD94_SHARED_CORE_BANDWIDTH_REPORT.md',metadata)
 (reports/'SOURCE_MANIFEST.json').write_text(json.dumps(dict(metadata,implementation='shared-urma-mem-ring8',split_summary_sha256=plan['split_summary_sha256'],input_summary_sha256=plan['input_summary_sha256'],input_manifest_sha256=plan['input_manifest_sha256']),indent=2),encoding='utf-8')
 (export/'EXPORT_SUMMARY.json').write_text(json.dumps(dict(status='EXPORTED_VERIFIED_REPORT_READY',npu_test_run=False,run_id=run,deployment_id=deployment,nodes=nodes,cases_passed=108,cases_failed=0,cases_pending=0,report_markdown=str(reports/'POD94_SHARED_CORE_BANDWIDTH_REPORT.md'),report_sha256=result['sha256'],comparison=dict(pairs=108,shared_faster=result['shared_faster'],shared_over_split_median=result['ratio_median'])),ensure_ascii=False,indent=2),encoding='utf-8')
 print(json.dumps(dict(status='EXPORTED_VERIFIED_REPORT_READY',npu_test_run=False,run_id=run,export_directory=str(export),report_markdown=str(reports/'POD94_SHARED_CORE_BANDWIDTH_REPORT.md'),cases_passed=108,files=sum(n['files'] for n in nodes),raw_bytes=sum(n['raw_bytes'] for n in nodes),comparison=dict(pairs=108,shared_faster=result['shared_faster'],shared_over_split_median=result['ratio_median']))));return 0
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
