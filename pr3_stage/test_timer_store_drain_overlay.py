import argparse
import ast
import hashlib
from pathlib import Path
import unittest

import timer_store_drain_overlay as overlay
from combine_timer_failure_capture import inject_worker as inject_capture

HEADER=None


class OverlayTests(unittest.TestCase):
    def test_composed_actual_worker_and_embedded_overlay_compile(self):
        worker=Path(__file__).with_name('pod2_stage_capability_worker.py').read_text(encoding='utf-8')
        result=overlay.inject_worker(inject_capture(worker));compile(result,'composed-worker','exec')
        calls=[n for n in ast.walk(ast.parse(result)) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='compile'
            and len(n.args)>1 and isinstance(n.args[1],ast.Constant) and n.args[1].value=='timer-store-drain-overlay']
        self.assertEqual(len(calls),1)
        compile(ast.literal_eval(calls[0].args[0]),'embedded-overlay','exec')
        self.assertIn("assert Path(deep_gemm.get_library_root_path()).resolve()==(overlay_root/'deep_gemm').resolve()",result)
    def test_exact_header_changes_only_enabled_flush_completion(self):
        if HEADER is None:self.skipTest('脚本方式传--base-header验证实际timer头')
        changed=overlay.patch_header(HEADER)
        self.assertEqual(changed.count('asc_sync_data_barrier(DSB_DDR);'),1)
        self.assertEqual(changed.split('template <>',1)[1],HEADER.split('template <>',1)[1])
        without_drain=changed.replace('        asc_sync_data_barrier(DSB_DDR);\n','').replace(
            '        // 实验候选：完成timer标量GM写回后再离开本lane。','        // 主机在 kernel/stream 完成后读取；不为 timer 额外 drain。')
        self.assertEqual(without_drain,HEADER)
        with self.assertRaises(AssertionError):overlay.patch_header(HEADER+'\n')


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--base-header',type=Path,required=True,help='已核验sha6e8b139的实际timer头；仅CPU生成候选并检查T0特化不变。')
    args,rest=p.parse_known_args();HEADER=args.base_header.read_text(encoding='utf-8')
    print('base_header_sha256='+hashlib.sha256(HEADER.encode()).hexdigest(),flush=True)
    print('overlay_header_sha256='+hashlib.sha256(overlay.patch_header(HEADER).encode()).hexdigest(),flush=True)
    unittest.main(argv=[__file__,*rest])
