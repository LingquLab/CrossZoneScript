"""验证解析、PID复用、跨窗口去重和未知状态，不访问实际设备。"""
import unittest

from counts import DeviceCounter,parse_pids


class MonitorCounts(unittest.TestCase):
    def test_empty_and_multiple_processes(self):
        self.assertEqual(parse_pids('NPU ID : 2\n',2),[])
        self.assertEqual(parse_pids('NPU ID : 2\nProcess id : 101\nProcess ID : 202\nProcess id : 101\n',2),[101,202])

    def test_unknown_output_never_becomes_idle(self):
        for text in ('NPU ID : 1','NPU ID : 2\nProcess id : unknown','unrecognized table','NPU ID : 2\nFailed to query process memory'):
            with self.assertRaises(ValueError):parse_pids(text,2)

    def test_baseline_and_new_process_and_reappearance(self):
        c=DeviceCounter();c.observe(['boot:101:100'])
        self.assertEqual(c.new,0)
        c.observe(['boot:101:100','boot:202:200']);self.assertEqual(c.new,1)
        c.observe([]);c.observe(['boot:202:200']);self.assertEqual(c.new,1)

    def test_cross_window_and_pid_reuse(self):
        a=DeviceCounter();a.observe([]);a.observe(['boot:101:100'])
        b=DeviceCounter(a.state());b.observe(['boot:101:100']);self.assertEqual(b.new,0)
        b.observe(['boot:101:300']);self.assertEqual(b.new,1)

    def test_failed_last_sample_is_unknown(self):
        c=DeviceCounter();c.observe([]);c.observe(['boot:101:100']);c.observe(None)
        self.assertEqual(c.new,1);self.assertIsNone(c.summary()['last_has_process'])
        self.assertEqual(c.failed_samples,1)

    def test_missing_birth_promotes_without_double_counting(self):
        c=DeviceCounter();c.observe([]);c.observe(['boot:101:?']);self.assertEqual(c.new,1)
        c.observe(['boot:101:100']);self.assertEqual(c.new,1)
        c.observe(['boot:101:?']);self.assertEqual(c.new,1)


if __name__=='__main__':unittest.main()
