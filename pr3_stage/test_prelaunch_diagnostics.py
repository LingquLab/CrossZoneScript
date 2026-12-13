"""启动前占用拒绝必须保留，失败时须先保存原始状态。"""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from run_urma_stage_performance import add_prelaunch_diagnostics

HOST="""def check():
    if True:
        before=helpers.occupancy()
        assert all(v=='idle' for v in before.values())
        launched.append(True)
"""


class PrelaunchTests(unittest.TestCase):
    def run_check(self,states):
        saved=[];launched=[]
        namespace=dict(helpers=SimpleNamespace(occupancy=lambda:states),snapshot={'all_idle':True},
            local=Path('/owned'),json=json,write=lambda path,data:saved.append((path,data)),launched=launched)
        exec(compile(add_prelaunch_diagnostics(HOST),'prelaunch-check','exec'),namespace)
        return namespace['check'],saved,launched

    def test_idle_preserves_launch_and_records(self):
        check,saved,launched=self.run_check({'0':'idle'});check()
        self.assertEqual(launched,[True]);self.assertFalse(saved[0][1]['npu_workloads_started'])

    def test_busy_prevents_launch_and_records_exact_state(self):
        check,saved,launched=self.run_check({'0':'busy'})
        with self.assertRaisesRegex(AssertionError,'busy'):check()
        self.assertEqual(launched,[]);self.assertEqual(saved[0][1]['occupancy'],{'0':'busy'})

    def test_unknown_prevents_launch_and_records_exact_state(self):
        check,saved,launched=self.run_check({'0':'unknown'})
        with self.assertRaisesRegex(AssertionError,'unknown'):check()
        self.assertEqual(launched,[]);self.assertEqual(saved[0][1]['occupancy'],{'0':'unknown'})


if __name__=='__main__':unittest.main()
