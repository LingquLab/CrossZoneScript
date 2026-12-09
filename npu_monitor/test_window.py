"""验证断流窗口保留去重状态、报告未知并返回失败；不连接服务器。"""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import window


class InterruptedWindow(unittest.TestCase):
    def test_disconnect_preserves_evidence_and_returns_failure(self):
        class Channel:
            def settimeout(self, value):pass
            def recv_exit_status(self):return -1

        class Transport:
            def is_active(self):return False
            def get_exception(self):return EOFError()

        class Client:
            def exec_command(self, command, timeout):
                sample=dict(type='sample',host='fixture',
                    devices={'0':dict(new_processes=1,last_process_count=1,last_has_process=True)},
                    state={'0':dict(initialized=True,seen=['boot:123:456'])})
                stdout=io.StringIO(json.dumps(dict(type='ready',host='fixture'))+'\n'+json.dumps(sample)+'\n')
                stdout.channel=Channel()
                return io.StringIO(),stdout,io.StringIO('local-only diagnostic')
            def get_transport(self):return Transport()
            def close(self):pass

        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch.object(window,'HOSTS',['fixture']),patch.object(window,'connect',return_value=Client()),\
                 patch.object(window.Path,'cwd',return_value=root),\
                 patch('sys.argv',['window.py','--window-index','1','--window-seconds','5']),\
                 patch('sys.stdout',new_callable=io.StringIO) as captured:
                result=window.main()
            self.assertEqual(result,1)
            report=json.loads(captured.getvalue())
            self.assertFalse(report['all_hosts_completed'])
            row=report['nodes'][0]
            self.assertIsNone(row['devices']['0']['last_has_process'])
            self.assertEqual(row['devices']['0']['new_processes'],1)
            self.assertEqual(row['ssh_transport_error_type'],'EOFError')
            self.assertEqual(row['remote_stderr_bytes'],21)
            self.assertNotIn('local-only diagnostic',captured.getvalue())
            state=json.loads((root/'run/npu-monitor/state.json').read_text())
            self.assertEqual(state['last_completed_window'],1)
            self.assertEqual(state['hosts']['fixture']['0']['seen'],['boot:123:456'])


if __name__=='__main__':unittest.main()
