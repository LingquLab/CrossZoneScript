"""CPU核对真实控制器/Host的timer子集传递及case计数，不调用SSH。"""
import argparse
import ast
import json
from pathlib import Path
import unittest

from run_urma_stage_performance import adapt_timer_subset
from run_e384_remaining_case import ORDER

CONTROLLER=HOST=None


class TimerSubsetTests(unittest.TestCase):
    def test_default_does_not_change_existing_paths(self):
        self.assertEqual(adapt_timer_subset(CONTROLLER,HOST,[0,1]),(CONTROLLER,HOST))

    def test_real_controller_and_host_select_exact_requested_timers(self):
        for timers in ([0],[1],[1,0]):
            controller,host=adapt_timer_subset(CONTROLLER,HOST,timers)
            compile(controller,'actual-controller','exec');compile(host,'actual-host','exec')
            update=next(n for n in ast.walk(ast.parse(controller)) if isinstance(n,ast.Call) and
                isinstance(n.func,ast.Attribute) and n.func.attr=='update' and any(k.arg=='timer_order' for k in n.keywords))
            expression=next(k.value for k in update.keywords if k.arg=='timer_order')
            selected=eval(compile(ast.Expression(expression),'selected-timers','eval'),{'requested':{'timers':timers},'reverse':False})
            self.assertEqual(selected,timers)
            self.assertNotIn("len(config['plan'])*2",controller)
            self.assertNotIn("len(CONFIG['plan'])*2",host)
            self.assertEqual(controller.count("len(config['plan'])*len(config['timer_order'])"),2)
            self.assertEqual(host.count("len(CONFIG['plan'])*len(CONFIG['timer_order'])"),1)
            self.assertIn("','.join(map(str,CONFIG['timer_order']))",host)
            self.assertEqual(eval("len(CONFIG['plan'])*len(CONFIG['timer_order'])",{'CONFIG':{'plan':[{}],'timer_order':selected}}),len(timers))

    def test_deferred_case_is_excluded_and_bad_timers_rejected(self):
        self.assertEqual(len(ORDER),9)
        self.assertNotIn((32,1),ORDER)
        self.assertEqual(ORDER[:5],[(32,0),(64,0),(256,0),(512,0),(1024,0)])
        for invalid in ([],[0,0],[2],[True]):
            with self.assertRaises(AssertionError):adapt_timer_subset(CONTROLLER,HOST,invalid)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--baseline-request',type=Path,required=True)
    args,rest=p.parse_known_args()
    request=json.loads(args.baseline_request.read_text(encoding='utf-8'))
    tree=ast.parse(request['execution']['script'])
    CONTROLLER=ast.literal_eval(tree.body[-1].value.args[0].args[0])
    payload=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    HOST=payload['host']
    for old in ("n.get('cases_verified')==12","len(report.get('cases',[]))==12"):
        assert CONTROLLER.count(old)==1
        CONTROLLER=CONTROLLER.replace(old,old.split('==')[0]+"==len(config['plan'])*2")
    unittest.main(argv=[__file__,*rest])
