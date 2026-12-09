"""报告的CPU检查：覆盖、比较口径、来源和不完整结果，不调用设备接口。"""
import copy
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from nightly_report import analyse,write_report


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name);self.run='fixture-run';self.current='a'*64;self.previous='b'*64
        catalog=json.loads(Path(__file__).with_name('nightly_cases.json').read_text());self.records=[]
        for index,spec in enumerate(catalog['cases']):
            config={k:v for k,v in spec.items() if k not in ('name','phase','world','native_suite')}
            latency=100.0
            if spec['phase']=='base' and config['mesh_transport']=='mem':latency=50
            if spec['phase']=='groups64' and config['group_mode']=='group32':latency=50
            path=config['mesh_transport']
            if spec['phase']=='ratio':
                pct=0 if path=='all_urma' else 100 if path=='all_mem' else int(path.removeprefix('all_mixed'))
                latency=50+abs(pct-40)
            nodes=spec['world']//8
            row=dict(name=spec['name'],phase=spec['phase'],nodes=nodes,qps=str(spec['six'])+':'+str(spec['two']),config=config,
                     status='PASS' if index<315 else 'PENDING',attempts=1 if index<315 else 0)
            if index<315:
                row.update(metrics=dict(p50_us=latency,payload_bytes={'total':1000},clos_transport_bytes={'urma':800,'mem':0},mesh_transport_bytes={'urma':200,'mem':0},
                                        bandwidth_gb_s_per_rank={p:{'p50':1000/latency} for p in ('clos','fullmesh','total')}),
                           logs={str(n):'/saved/source-run/rank-logs-'+str(n) for n in range(nodes)},measured_deployment_id=self.previous if index<144 else self.current,measured_run_id='source-run')
            self.records.append(row)
        cfg=dict(deployment_id=self.current,revision='c'*40,burst_revision='d'*40)
        self.write(self.root/'cluster.json',cfg)
        self.parent=self.root/'state'/('all-nightly-'+self.run)/'summary.json'
        self.write(self.parent,dict(run_id=self.run,deployment_id=self.current,status='INCOMPLETE',cases_passed=315,cases_failed=0,cases_pending=5,cases_carried=144))
        for suite,suffix,revision in [('dispatch','-d',cfg['revision']),('burst','-b',cfg['burst_revision'])]:
            records={r['name']:{k:v for k,v in r.items() if k!='name'} for r in self.records if (r['phase']=='burst')==(suite=='burst')}
            self.write(self.child(suffix),dict(run_id=self.run+suffix,revision=revision,deployment_id=self.current,status='PASS' if suite=='dispatch' else 'INCOMPLETE',cases=records,
                                             cleanup=[dict(node=n,status='PASS',owned_remaining=0) for n in range(8)]))
        for identifier in (self.current,self.previous):self.write(self.manifest(identifier),{'suites':{'dispatch':{'source':'s','sdk':'k','binary':'b'},'burst':{'source':'t'}}})

    def child(self,suffix):return self.root/'state'/('dispatch-nightly-'+self.run+suffix)/'summary.json'
    def manifest(self,identifier):return self.root/'deployments'/identifier/'manifest.json'
    def write(self,path,value):path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value))

    def test_partial_report_and_sources(self):
        before={p:p.read_bytes() for p in self.root.rglob('*.json')}
        result=write_report(self.root,self.run);directory=Path(result['report_directory'])
        self.assertEqual((result['cases_passed'],result['cases_pending'],result['cases_carried']),(315,5,144))
        self.assertEqual(result['result_status'],'PARTIAL');self.assertFalse(result['npu_test_run'])
        with (directory/'results.csv').open() as stream:rows=list(csv.DictReader(stream))
        self.assertEqual(len(rows),320);self.assertEqual(sum(r['status']=='PASS' for r in rows),315)
        self.assertEqual(sum(bool(r['p50_us']) for r in rows),315)
        with (directory/'pending.csv').open() as stream:self.assertEqual(len(list(csv.DictReader(stream))),5)
        for name,digest in json.loads((directory/'FILES.json').read_text()).items():self.assertEqual(hashlib.sha256((directory/name).read_bytes()).hexdigest(),digest)
        self.assertIn('部分报告',(directory/'REPORT.md').read_text())
        self.assertEqual(write_report(self.root,self.run),result)
        self.assertTrue(all(p.read_bytes()==value for p,value in before.items()))

    def test_comparisons_match_configuration(self):
        result=analyse(self.records)
        for category in ('mesh_mem_vs_urma','dual32_vs_flat64'):
            rows=[r for r in result['comparisons'] if r['comparison']==category]
            self.assertEqual(len(rows),36);self.assertTrue(all(r['p50_time_ratio']==2 for r in rows))
        self.assertEqual(len(result['ratio_best_observed']),18)
        self.assertTrue(all(r['available_ratios']==6 and r['best_observed_target_mte_pct']==40 for r in result['ratio_best_observed']))

    def test_invalid_metric_and_ledger_rejected(self):
        for kind in ('nan','ledger','missing','duplicate'):
            rows=copy.deepcopy(self.records)
            if kind=='nan':rows[0]['metrics']['p50_us']=float('nan')
            if kind=='ledger':rows[0]['metrics']['payload_bytes']['total']=999
            if kind=='missing':rows.pop()
            if kind=='duplicate':rows[0]['name']=rows[1]['name']
            with self.subTest(kind=kind),self.assertRaises(AssertionError):analyse(rows)

    def test_active_controller_and_missing_provenance_rejected(self):
        lock=self.root/'state/nightly-suite.active.json';lock.touch()
        with self.assertRaisesRegex(AssertionError,'CONTROLLER_ACTIVE'):write_report(self.root,self.run)
        lock.unlink();path=self.child('-d');data=json.loads(path.read_text());next(iter(data['cases'].values())).pop('measured_run_id');self.write(path,data)
        with self.assertRaisesRegex(AssertionError,'PROVENANCE_MISSING'):write_report(self.root,self.run)

    def test_different_measurement_deployment_rejected(self):
        self.write(self.manifest(self.previous),{'suites':{'dispatch':{'binary':'changed'}}})
        with self.assertRaisesRegex(AssertionError,'MEASUREMENT_DEPLOYMENTS_DIFFER'):write_report(self.root,self.run)

    def test_standalone_regeneration(self):
        self.write(self.root/'state'/('dispatch-nightly-ready-'+'c'*12)/'current-run.json',{'run_id':self.run})
        source=Path(__file__).with_name('nightly_report.py').read_text()
        first=write_report(self.root,self.run,source);script=Path(first['report_directory'])/'regenerate_report.py'
        process=subprocess.run([sys.executable,str(script),'--root',str(self.root)],capture_output=True,text=True,timeout=15)
        self.assertEqual(process.returncode,0,process.stderr)
        self.assertEqual(json.loads(process.stdout),first)


if __name__=='__main__':unittest.main()
