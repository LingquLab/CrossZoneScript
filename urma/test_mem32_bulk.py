"""用真实扫描矩阵模拟控制器，验证全量重测、批次边界、释放间隔及运行名。"""
import ast
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pod_run_mem32_bulk import batch_controller,REMOTE
from pod_run_shared_scan import ratio_controller


class BulkTests(unittest.TestCase):
    def test_fresh_full_matrix_scheduling_and_release(self):
        self.check_scheduling(False)

    def test_shared_ratio_subset_does_not_run_other_phases(self):
        self.check_scheduling(True)

    def check_scheduling(self, ratio_only):
        cases=json.loads(Path(__file__).with_name('nightly_cases.json').read_text())['cases']
        cases=[c for c in cases if c['phase']!='burst']
        phases={}
        for c in cases:
            phase=phases.setdefault(c['phase'],dict(nodes=c['world']//8,specs={},groups={}))
            phase['specs'][c['name']]={k:v for k,v in c.items() if k not in ('name','phase','world','warmup','samples','native_suite')}
            qp=str(c['six'])+':'+str(c['two']);phase['groups'].setdefault(qp,[]).append(c['name'])
        clock=[0.0];runs=[];released=[];events=[]
        class Transport:
            hosts=['seed']+['host'+str(n) for n in range(1,8)]
            def __init__(self,args,work):pass
            def call(self,node,source,budget,label):
                cfg=ast.literal_eval(source.split('\n',1)[0].split('=',1)[1]);action=cfg['action']
                row=dict(node=node,revision=cfg['revision'],run_id=cfg['run_id'],status='PASS')
                if action=='nightly_prepare':row['nightly_cases']=312
                elif action=='nightly_plan':row['phases']=phases
                elif action=='gate':row.update(status='OBSERVED',all_idle=True,devices=[dict(state='idle')]*8)
                elif action=='run':
                    names=[n for n in phases[cfg['nightly_phase']]['groups'][cfg['qps']] if n not in cfg['skip_cases']]
                    if node==0:
                        if released:self_outer.assertGreaterEqual(clock[0]-released[-1],60)
                        self_outer.assertLessEqual(cfg['batch_timeout_seconds'],570)
                        runs.append(names);events.append(('run',clock[0]))
                    row.update(npu_test_run=True,owned_remaining=0,output='/saved')
                elif action=='cleanup':
                    row['owned_remaining']=0
                    if node==0:released.append(clock[0]);events.append(('release',clock[0]))
                elif action=='harvest':
                    names=[n for n in phases[cfg['nightly_phase']]['groups'][cfg['qps']] if n not in cfg['skip_cases']]
                    row.update(cases=names,passed_cases=names,metrics={n:dict(p50_us=1) for n in names})
                return row
        self_outer=self
        original=Path(__file__).with_name('pod_run_grouped_nightly.py').read_text()
        selected=[c['name'] for c in cases if not ratio_only or c['phase']=='ratio']
        text=(ratio_controller if ratio_only else batch_controller)(original)
        namespace={'__name__':'tested_bulk','__file__':str(Path(__file__))}
        with tempfile.TemporaryDirectory() as temp:
            work=Path(temp);stage=work/'basic-cluster-stage-589a3af5ca92';stage.mkdir()
            (stage/'summary.json').write_text(json.dumps(dict(status='PASS',revision='589a3af5ca92d774a29097f712854b68c88f1afd',runtime='host',nodes=[dict(artifacts=[])])))
            def sleep(seconds):clock[0]+=seconds
            with patch.dict(sys.modules,{'pod_transport':SimpleNamespace(PodTransport=Transport)}),patch('os.getcwd',return_value=str(work)),patch('time.monotonic',side_effect=lambda:clock[0]),patch('time.sleep',side_effect=sleep):
                exec(compile(text,'bulk-controller','exec'),namespace)
                code=namespace['main'](dict(revision='589a3af5ca92d774a29097f712854b68c88f1afd',run_id='cpu-full-scan',runtime='host',start=True,batch_size=108,batch_window_seconds=570,cooldown_seconds=60,retry_failed=0,max_wall_seconds=1800,deployment_id='a'*64,selected_case_names=selected))
            self.assertEqual(code,0)
            flat=[n for group in runs for n in group]
            self.assertEqual(len(flat),len(selected));self.assertEqual(len(set(flat)),len(selected))
            self.assertEqual(set(flat),set(selected))
            self.assertEqual(len(runs),1 if ratio_only else 6)
            self.assertLessEqual(max(map(len,runs)),108)
            self.assertEqual(len(events),2 if ratio_only else 12)

    def test_remote_script_compiles(self):
        compile(REMOTE,'bulk-remote','exec')
        self.assertIn("alias=dict(binary,name='python3')",REMOTE)
        self.assertIn("assert 'resume_run_id' not in settings",REMOTE)


if __name__=='__main__':unittest.main()
