"""Validate joint admission and session-wide serialization without devices."""
import tempfile
from pathlib import Path
import unittest

from coordinator import admitted_to_launch, experiment_lock


class CoordinatorTests(unittest.TestCase):
    def test_both_hosts_must_have_recent_arm(self):
        self.assertFalse(admitted_to_launch({'a': 10}, ['a', 'b'], 10.1))
        self.assertFalse(admitted_to_launch({'a': 8, 'b': 10}, ['a', 'b'], 10.1))
        self.assertTrue(admitted_to_launch({'a': 10, 'b': 10.1}, ['a', 'b'], 10.2))

    def test_parallel_experiment_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'experiment.lock'
            with experiment_lock(path):
                with self.assertRaises(OSError):
                    with experiment_lock(path):
                        self.fail('second experiment entered')
            with experiment_lock(path):
                pass


if __name__ == '__main__':
    unittest.main()
