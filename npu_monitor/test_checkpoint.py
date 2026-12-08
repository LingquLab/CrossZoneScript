"""检查瞬时文件占用重试和持久错误的可见性。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from checkpoint import write_state


class CheckpointRetry(unittest.TestCase):
    def test_transient_replace_error_recovers_without_corrupting_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'state.json'
            path.write_text('{"old":1}')
            original=Path.replace
            calls=[]
            def flaky(source,target):
                calls.append(1)
                if len(calls)==1:raise PermissionError('temporarily in use')
                return original(source,target)
            with patch.object(Path,'replace',flaky),patch('checkpoint.time.sleep'):
                write_state(path,{'last_completed_window':7})
            self.assertEqual(len(calls),2)
            self.assertEqual(json.loads(path.read_text()),{'last_completed_window':7})

    def test_persistent_failure_preserves_previous_state_and_raises(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'state.json'
            path.write_text('{"old":1}')
            with patch.object(Path,'replace',side_effect=PermissionError('in use')),patch('checkpoint.time.sleep'):
                with self.assertRaises(PermissionError):write_state(path,{'new':2},attempts=2)
            self.assertEqual(json.loads(path.read_text()),{'old':1})


if __name__=='__main__':unittest.main()
