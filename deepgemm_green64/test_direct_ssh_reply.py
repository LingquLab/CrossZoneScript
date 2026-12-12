"""回归检查SSH传输信息不会覆盖远端业务端口。"""
from contextlib import nullcontext
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from direct_ssh import DirectSSH


class ReplyTests(unittest.TestCase):
    def run_reply(self, payload):
        class Child:
            returncode=0

            def __init__(self, argv, **options):
                self.output=options['stdout']
                self.argv=argv

            def communicate(self, input, timeout):
                self.output.write((json.dumps(payload)+'\n').encode())

        with tempfile.TemporaryDirectory() as temporary:
            base=Path(temporary)
            connection=DirectSSH(base/'logs','unused in test')
            connection.local=base/'prompts'
            connection.local.mkdir()
            connection.helper=base/'unused-helper.exe'
            connection.secret='fixture'
            with patch('direct_ssh.socket.create_connection',return_value=nullcontext()), \
                 patch('direct_ssh.subprocess.Popen',Child), \
                 patch('direct_ssh.subprocess.CREATE_NO_WINDOW',0,create=True):
                return connection.run('7.248.102.65','print("unused")','reply')

    def test_remote_business_port_survives_ssh_metadata(self):
        actual=self.run_reply(dict(port=43121,bootstrap_port=43121,domain=121))
        self.assertEqual(actual['port'],43121)
        self.assertEqual(actual['bootstrap_port'],43121)
        self.assertEqual(actual['ssh_port'],22)
        self.assertEqual(actual['host'],'7.248.102.65')
        self.assertEqual(actual['status'],'queried')

    def test_reply_without_business_port_keeps_legacy_ssh_port(self):
        actual=self.run_reply(dict(status='PASS',ranks_verified=8))
        self.assertEqual(actual['port'],22)
        self.assertEqual(actual['ssh_port'],22)
        self.assertEqual(actual['status'],'PASS')


if __name__=='__main__':
    unittest.main()
