"""旧摘要字段兼容不能隐藏原窗口身份冲突。"""
import unittest

from collect_saved_stage_performance import CANDIDATE,WORKER_SHA,verify_saved_identity


class SavedIdentityTests(unittest.TestCase):
    def setUp(self):
        self.row=dict(status='PASS',cleanup_confirmed=True,op_mode='dispatch',
            control_dir='/saved/window',candidate=CANDIDATE,worker_sha256=WORKER_SHA)
        self.config=dict(mode='dispatch',transport='mte',backend='tilexr',control='/saved/window',
            batches=[1024],candidate=CANDIDATE,worker_sha256=WORKER_SHA,dispatch_urma_write=True)

    def test_old_summary_uses_saved_config(self):
        self.assertEqual(verify_saved_identity(self.row,self.config,'dispatch','mte'),'mte')

    def test_new_summary_agrees_with_config(self):
        self.row['transport']='mte'
        self.assertEqual(verify_saved_identity(self.row,self.config,'dispatch','mte'),'mte')

    def test_conflicting_transport_is_rejected(self):
        self.row['transport']='urma6'
        with self.assertRaises(AssertionError):verify_saved_identity(self.row,self.config,'dispatch','mte')

    def test_wrong_config_is_rejected(self):
        self.config['transport']='urma6'
        with self.assertRaises(AssertionError):verify_saved_identity(self.row,self.config,'dispatch','mte')

    def test_unrelated_window_is_rejected(self):
        self.config['control']='/other/window'
        with self.assertRaises(AssertionError):verify_saved_identity(self.row,self.config,'dispatch','mte')


if __name__=='__main__':unittest.main()
