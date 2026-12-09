"""CPU检查：带宽条件对比、原始日志导出、散列及安全解压。"""
import csv
import io
import json
from pathlib import Path
import subprocess
import tarfile
import unittest
from unittest.mock import patch

import bandwidth_comparison as comparison
from pod_export_bandwidth_scan import extract_verified,windows_extended_name
from pod_transport import PodTransport
from scan_data_archive import export_plan,package_node,sha256_file
from scan_timing_audit import audit_memory_timing
import test_nightly_report
import mem32_data_export
from mem32_compact_report import write_compact_report


class BandwidthExportTests(unittest.TestCase):
    def setUp(self):
        self.fixture=test_nightly_report.ReportTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.root=self.fixture.root;self.records=self.fixture.records

    def test_bandwidth_tables_and_pairs(self):
        rows=comparison.normalise(self.records);tables,pairs=comparison.build_tables(rows)
        self.assertEqual({t['category']:len(t['entries']) for t in tables},{'base':18,'topology':18,'ratio':18,'tails':18,'burst':4})
        self.assertEqual(len([r for r in pairs if r['comparison'].startswith('FullMesh_MTE_vs_URMA')]),36)
        self.assertTrue(all(r['bandwidth_ratio']==2 for r in pairs if r['comparison'].startswith('FullMesh_MTE_vs_URMA')))
        ratio=next(t for t in tables if t['category']=='ratio');self.assertTrue(all(e['best']=='40%' for e in ratio['entries']))
        burst=next(t for t in tables if t['category']=='burst')
        self.assertIsNone(burst['entries'][3]['best'])
        self.assertTrue(all(e['values']['group32p_nodrain']['total_gb_s_per_card'] is None for e in burst['entries']))
        source=self.root/'cases.json';source.write_text(json.dumps(self.records));result=comparison.write_comparison(source,self.root/'comparison')
        self.assertEqual(result['cases_passed'],315)
        with (self.root/'comparison/bandwidth_by_condition.csv').open(encoding='utf-8-sig') as stream:csv_rows=list(csv.DictReader(stream))
        self.assertEqual(sum(bool(r['total_gb_s_per_card']) for r in csv_rows),315)
        self.assertEqual(len(csv_rows),320)
        text=(self.root/'comparison/BANDWIDTH_COMPARISON.html').read_text();self.assertNotIn('src="http',text);self.assertIn('clos_gb_s_per_card',text)

    def test_single_markdown_has_three_scenarios_and_all_details(self):
        source=self.root/'cases.json';source.write_text(json.dumps(self.records));output=self.root/'report.md'
        result=comparison.write_markdown_document(source,output);text=output.read_text()
        self.assertEqual(result['detail_rows'],315)
        self.assertEqual([line for line in text.splitlines() if line.startswith(('## 1.','## 2.','## 3.'))],
                         ['## 1. 基础Dispatch带宽扫描','## 2. 分组发送的带宽','## 3. 按比例分流的带宽'])
        appendix=text.split('## 附录A：',1)[1].split('## 附录B：',1)[0]
        self.assertEqual(sum(line.startswith('| ') for line in appendix.splitlines()),317)
        self.assertIn('跨节点带宽（GB/s/rank）',appendix);self.assertIn('同节点带宽（GB/s/rank）',appendix)
        self.assertEqual(text.count('`h5120-bs256-write-bf16-'),5)

    def test_dispatch_only_mem32_report_has_no_old_implementation_warning(self):
        records=[r for r in self.records if r['phase']!='burst']
        source=self.root/'mem32-cases.json';source.write_text(json.dumps(records))
        target=self.root/'mem32-report.md'
        result=comparison.write_markdown_document(source,target,implementation='mem32-ring8')
        text=target.read_text()
        self.assertEqual(result['dispatch_passed'],312);self.assertEqual(result['detail_rows'],312)
        self.assertIn('32个AIV memory worker',text)
        self.assertNotIn('只配置8个memory worker',text)
        self.assertNotIn('burst-ready补充数据及待完成项',text)
        self.assertEqual(len([s for s in text.splitlines() if s.startswith(('## 1.','## 2.','## 3.'))]),3)

    def test_mem32_archive_covers_current_run_only(self):
        base=self.root;home=base/'mem32-bulk';suite=base/'mem32-canary/suites/589a3af5ca92';run='pod94-mem32-bulk-fixture'
        folder=suite/'results/watch'/run/'batch0001-base';folder.mkdir(parents=True)
        for rank in range(8):(folder/('rank'+str(rank)+'.log')).write_text('current result\n')
        state=home/'state'/('dispatch-nightly-'+run);state.mkdir(parents=True)
        for name in ('summary.json','results.csv','failures.json'):(state/name).write_text('{}')
        for name in ('MANIFEST.json','latest.json'):(home/name).write_text('{}')
        (home/'cluster.json').write_text('NOT_EXPORTED')
        with patch.multiple(mem32_data_export,BASE=base,HOME=home,SUITE=suite):
            result=mem32_data_export.package_node(0,run,[folder.relative_to(base).as_posix()])
            again=mem32_data_export.package_node(0,run,[folder.relative_to(base).as_posix()])
        self.assertEqual(result,again)
        with tarfile.open(result['archive']) as tar:
            self.assertFalse(any(name.endswith('/cluster.json') for name in tar.getnames()))
        extract_verified(result['archive'],base/'unpacked-mem32',0,result)
        self.assertEqual(result['file_count'],13)

    def test_compact_report_includes_specs_and_parallel_values(self):
        records=[dict(r,measured_run_id='new-run',measured_deployment_id='d'*64) for r in self.records if r['phase']!='burst']
        source=self.root/'compact-cases.json';source.write_text(json.dumps(records));target=self.root/'compact.md'
        metadata=dict(run_id='new-run',deployment_id='d'*64,baseline_revision='c'*40,
                      batches=[dict(npu_window_seconds=40)]*6)
        result=write_compact_report(source,target,metadata);text=target.read_text()
        self.assertEqual(result['detail_rows'],312)
        self.assertIn('通信耗时P50（μs）[URMA/MEM]',text)
        self.assertIn('每rank总有效带宽（GB/s/rank）[0/20/40/60/80/100%]',text)
        self.assertIn('不是两个独立32P communicator',text)
        self.assertIn('32个AIV worker',text)
        self.assertIn('本轮没有额外stage pause',text)
        self.assertIn('已经除以rank数量',text)
        self.assertIn('**20.00**',text)
        self.assertEqual(sum(result['ratio_best_observed'].values()),18)

    def test_saved_event_samples_reproduce_metrics(self):
        folder='suites/r/results/watch/pod94-batch-fixture/batch0001-base';local=self.root/'raw/node0'/folder;local.mkdir(parents=True)
        lines=[]
        for record in self.records:
            if record['status']!='PASS' or record['phase']=='burst':continue
            latency=record['metrics']['p50_us'];world=record['nodes']*8
            record['metrics']['bandwidth_gb_s_per_rank']['total']['p50']=1000/(1000*latency*world)
            record['logs']['0']='/opt/tilexr-comm-nightly-86d5/'+folder
            lines.append('URMA_CASE_BEGIN '+record['name'])
            lines.extend('URMA_SAMPLE '+json.dumps([latency]*world) for _ in range(5))
        source=self.root/'cases.json';source.write_text(json.dumps(self.records));(local/'rank0.log').write_text('\n'.join(lines))
        result=audit_memory_timing(source,self.root)
        self.assertEqual(result['pairs_checked'],6)
        self.assertTrue(all(r['mem_timing']['worst_to_median_rank']==1 and r['payload_equal'] for r in result['cases']))

    def test_archive_hashes_and_credential_exclusion(self):
        folder=self.root/'suites'/('c'*12)/'results/watch/pod94-batch-fixture/batch0001-base'
        folder.mkdir(parents=True)
        for rank in range(8):(folder/('rank'+str(rank)+'.log')).write_text('RAW_SAMPLE '+str(rank)+'\n')
        for suffix in ('-d','-b'):
            path=self.fixture.child(suffix);data=json.loads(path.read_text())
            for case in data['cases'].values():
                if case['status']=='PASS':case['logs']={str(n):str(folder) for n in range(case['nodes'])}
            self.fixture.write(path,data)
        test_nightly_report.write_report(self.root,self.fixture.run,Path(__file__).with_name('nightly_report.py').read_text())
        controller=self.root/'controller';controller.mkdir();(controller/'nightly_cases.json').write_text('{}')
        (self.root/'.ssh').mkdir();(self.root/'.ssh/private_key').write_text('DO_NOT_EXPORT')
        private=self.root/'state/all-nightly-pod94-batch-fixture/dispatch-args.json';private.parent.mkdir();private.write_text('{"password":"DO_NOT_EXPORT"}')
        plan=export_plan(self.root,self.fixture.run)
        package=package_node(self.root,0,self.fixture.run,'fixture-export',plan['required']['0'],plan['report_relative'])
        self.assertEqual(package['status'],'PACKAGED')
        self.assertEqual(package_node(self.root,0,self.fixture.run,'fixture-export',plan['required']['0'],plan['report_relative']),package)
        self.assertEqual(sha256_file(package['archive']),package['archive_sha256'])
        with tarfile.open(package['archive']) as bundle:
            names=bundle.getnames();self.assertFalse(any('.ssh' in p or 'args.json' in p or p.endswith('/cluster.json') for p in names))
        destination=self.root/'download';count=extract_verified(package['archive'],destination,0,package)
        self.assertEqual(count,package['file_count']);self.assertEqual((destination/'node0'/folder.relative_to(self.root)/'rank0.log').read_text(),'RAW_SAMPLE 0\n')
        corrupt=self.root/'corrupt.tar.gz'
        with tarfile.open(package['archive']) as original,tarfile.open(corrupt,'w:gz') as modified:
            for member in original.getmembers():
                with original.extractfile(member) as stream:data=stream.read()
                if member.name.endswith('/rank0.log'):data=b'changed';member.size=len(data)
                modified.addfile(member,io.BytesIO(data))
        with self.assertRaisesRegex(AssertionError,'EXTRACTED_FILE_HASH_MISMATCH'):extract_verified(corrupt,self.root/'corrupt-extraction',0,package)

    def test_missing_accepted_log_rejected(self):
        folder=self.root/'suites/r/results/watch/pod94-batch-fixture/a';folder.mkdir(parents=True)
        with self.assertRaisesRegex(AssertionError,'ACCEPTED_RANK_LOG_MISSING'):
            package_node(self.root,0,self.fixture.run,'missing-export',[folder.relative_to(self.root).as_posix()],'reports/missing')

    def test_unsafe_archive_rejected_before_write(self):
        for kind in ('traversal','symlink','duplicate'):
            path=self.root/(kind+'.tar.gz')
            with tarfile.open(path,'w:gz') as bundle:
                item=tarfile.TarInfo('../escape' if kind=='traversal' else 'node0/example')
                if kind=='symlink':item.type=tarfile.SYMTYPE;item.linkname='/outside'
                bundle.addfile(item,io.BytesIO())
                if kind=='duplicate':bundle.addfile(item,io.BytesIO())
            with self.subTest(kind=kind),self.assertRaises(AssertionError):extract_verified(path,self.root/'unpack',0,{'run_id':'x'})
        self.assertFalse((self.root/'escape').exists())

    def test_windows_long_path_names(self):
        self.assertEqual(windows_extended_name(r'D:\project\测试结果\raw'),r'\\?\D:\project\测试结果\raw')
        self.assertEqual(windows_extended_name(r'\\server\share\results'),r'\\?\UNC\server\share\results')
        self.assertEqual(windows_extended_name(r'\\?\D:\results'),r'\\?\D:\results')
        with self.assertRaises(AssertionError):windows_extended_name('relative/path')

    def test_download_stream_is_not_returned_as_output(self):
        transport=object.__new__(PodTransport);transport.hosts=['host'];transport.inventory=None;transport.args={'credential_file':'local-only'};transport.ssh=Path('/ssh');transport.known=Path('/known')
        data=b'\x00\xffARCHIVE';destination=self.root/'archive.gz'
        def run(argv,**kwargs):
            self.assertNotIn('SECRET_PASSWORD',' '.join(argv));self.assertEqual(kwargs['stderr'],subprocess.PIPE)
            kwargs['stdout'].write(data);return subprocess.CompletedProcess(argv,0,b'',b'')
        with patch('pod_transport.read_credentials',return_value=('root','SECRET_PASSWORD',22,{'host'})),patch('pod_transport.auth_options',return_value=['-i','local-key']),patch('pod_transport.subprocess.run',side_effect=run):
            self.assertEqual(transport.download_file(0,'/opt/tilexr-comm-nightly-86d5/exports/test/node0.tar.gz',destination),len(data))
        self.assertEqual(destination.read_bytes(),data)
        with self.assertRaises(AssertionError):transport.download_file(0,'/opt/tilexr-comm-nightly-86d5/exports/../../.ssh/key',destination)


if __name__=='__main__':unittest.main()
